"""Read Codex quotas and open the corresponding local ChatGPT sessions."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
import json
from http.client import HTTPConnection, HTTPException
import math
import os
import plistlib
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4
import webbrowser

ROOT = Path(__file__).resolve().parent
SUPPORT = Path.home() / "Library/Application Support/CodexQuotaDashboard"
SECOND_PROFILE = SUPPORT / "second-account"
REGISTRY = SUPPORT / "accounts.json"
BROWSER_PROFILES = SUPPORT / "browser-profiles"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
BUILT_IN_ACCOUNTS = ({"id": "main", "name": "主账号"}, {"id": "second", "name": "第二账号"})
DESKTOP_LOCK = threading.Lock()
PORT = 18764
SERVICE_LABEL = "local.codex-quota-dashboard"
PRIVATE_NETWORKS = tuple(ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
CODEX = shutil.which("codex", path=f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
SNAPSHOTS = {}
READS = {}
LAST_READ = {}
STATE_LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=4)
LOGIN_POOL = ThreadPoolExecutor(max_workers=1)
ACTIVE_LOGIN = None
LOGIN_CANCEL = threading.Event()
LOGIN_STATES = {}


def prepare():
    SUPPORT.mkdir(mode=0o700, parents=True, exist_ok=True)
    prepare_profile(SECOND_PROFILE)


def prepare_profile(profile):
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = profile / "config.toml"
    with suppress(FileExistsError):
        with config.open("x", encoding="utf-8") as file:
            file.write('cli_auth_credentials_store = "file"\n')


def profile_path(account_id):
    if account_id == "main":
        return Path.home() / ".codex"
    if account_id == "second":
        return SECOND_PROFILE
    return SUPPORT / "codex-profiles" / account_id


def list_accounts():
    try:
        extra = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except FileNotFoundError:
        extra = []
    return [*BUILT_IN_ACCOUNTS, *extra]


def add_account(name):
    with STATE_LOCK:
        accounts = list_accounts()
        account = {"id": uuid4().hex, "name": name or f"账号 {len(accounts) + 1}"}
        prepare_profile(profile_path(account["id"]))
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=SUPPORT, delete=False) as file:
            temp_path = file.name
            try:
                json.dump([*accounts[len(BUILT_IN_ACCOUNTS):], account], file, ensure_ascii=False)
                file.flush()
                os.replace(temp_path, REGISTRY)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temp_path)
        return account


def access_key():
    path = SUPPORT / "access-key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="ascii").strip()
    key = secrets.token_urlsafe(24)
    with os.fdopen(fd, "w", encoding="ascii") as file:
        file.write(key)
    return key


def profile_env(profile):
    env = os.environ.copy()
    env["CODEX_HOME"] = str(profile)
    return env


@asynccontextmanager
async def codex_connection(profile):
    proc = await asyncio.create_subprocess_exec(
        CODEX, "app-server", env=profile_env(profile), cwd=SUPPORT,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def send(method, request_id=None, params=None):
        message = {"method": method}
        if request_id is not None:
            message["id"] = request_id
        if params is not None:
            message["params"] = params
        proc.stdin.write((json.dumps(message) + "\n").encode())
        await proc.stdin.drain()

    async def receive(predicate):
        while line := await proc.stdout.readline():
            message = json.loads(line)
            if predicate(message):
                return message
        raise RuntimeError("Codex RPC closed")

    async def result(request_id):
        message = await receive(lambda message: message.get("id") == request_id)
        if "error" in message:
            raise RuntimeError("Codex RPC failed")
        return message["result"]

    try:
        await send("initialize", 0, {"clientInfo": {"name": "codex-quota-dashboard", "version": "1.0"}})
        await result(0)
        await send("initialized")
        yield send, result, receive
    finally:
        with suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


async def read_profile(profile):
    async with codex_connection(profile) as (send, result, _):
        await send("account/read", 1, {"refreshToken": False})
        account = (await result(1)).get("account")
        if not account or account.get("type") != "chatgpt":
            return {"state": "login"}, None
        await send("account/rateLimits/read", 2)
        limits = await result(2)
        bucket = (limits.get("rateLimitsByLimitId") or {}).get("codex") or limits.get("rateLimits") or {}
        windows = [
            normalized for name in ("primary", "secondary")
            if (normalized := normalize(bucket.get(name), name))
        ]
        return {
            "state": "ready" if windows else "unavailable",
            "updatedAt": int(time.time()),
            "windows": windows,
        }, (account.get("email") or "").strip().casefold() or None


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def normalize(window, name):
    if not isinstance(window, dict):
        return None
    used, duration, reset = (window.get(field) for field in ("usedPercent", "windowDurationMins", "resetsAt"))
    return {
        "kind": name,
        "remaining": 100 - max(0, min(100, used)) if finite(used) else None,
        "duration": duration if finite(duration) and duration > 0 else None,
        "resetAt": reset if finite(reset) and 0 < reset < 253402300800 else None,
    }


def collect(profile, previous):
    try:
        return asyncio.run(asyncio.wait_for(read_profile(profile), timeout=18))
    except Exception:
        state = "stale" if previous.get("windows") else "error"
        return {**previous, "state": state}, None


def snapshot(force, local):
    with STATE_LOCK:
        now = time.monotonic()
        accounts = []
        identities = set()
        for account in list_accounts():
            account_id = account["id"]
            profile = profile_path(account_id)
            auth_stamp = None
            with suppress(FileNotFoundError):
                auth_stamp = (profile / "auth.json").stat().st_mtime_ns
            previous_time, previous_stamp = LAST_READ.get(account_id, (float("-inf"), None))
            pending = READS.get(account_id)
            if pending and pending.done():
                SNAPSHOTS[account_id] = pending.result()
                del READS[account_id]
            record, identity = SNAPSHOTS.get(account_id, ({"state": "checking"}, None))
            if account_id not in READS and (
                auth_stamp != previous_stamp or now - previous_time >= (20 if force else 60)
            ):
                READS[account_id] = POOL.submit(collect, profile, record)
                LAST_READ[account_id] = (now, auth_stamp)
            if identity:
                if identity in identities:
                    record = {"state": "duplicate"}
                identities.add(identity)
            entry = {**account, **record}
            if local and account_id in LOGIN_STATES:
                entry["loginState"] = LOGIN_STATES[account_id]
            accounts.append(entry)
        signing_in = local and any(state == "pending" for state in LOGIN_STATES.values())
        return accounts, bool(READS) or signing_in


def open_desktop(account_id):
    if account_id == "main":
        directory = Path.home() / "Library/Application Support/Codex"
    else:
        directory = SUPPORT / "desktop-profiles" / account_id
    with DESKTOP_LOCK:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(
            [SUPPORT / "app/codex-launcher", profile_path(account_id), directory],
            check=True, timeout=10,
        )


def open_chrome(account_id, url="https://chatgpt.com/"):
    profile = BROWSER_PROFILES / account_id
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    command = [str(CHROME), f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", url]
    process = subprocess.Popen(
        command, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        code = process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        threading.Thread(target=process.wait, daemon=True).start()
        return
    if code != 0:
        raise subprocess.CalledProcessError(code, command)


async def authorize_account(account_id):
    async with codex_connection(profile_path(account_id)) as (send, result, receive):
        await send("account/login/start", 3, {"type": "chatgpt"})
        login = await asyncio.wait_for(result(3), timeout=15)
        url = urlsplit(login["authUrl"])
        if url.scheme != "https" or url.hostname not in {"auth.openai.com", "chatgpt.com"}:
            raise RuntimeError("Unexpected login URL")
        if LOGIN_CANCEL.is_set():
            return
        await asyncio.to_thread(open_chrome, account_id, login["authUrl"])
        completion = asyncio.create_task(receive(
            lambda message: message.get("method") == "account/login/completed"
            and message.get("params", {}).get("loginId") == login["loginId"]
        ))
        try:
            while not LOGIN_CANCEL.is_set():
                done, _ = await asyncio.wait({completion}, timeout=1)
                if done:
                    if not completion.result()["params"].get("success"):
                        raise RuntimeError("Sign-in failed")
                    return
        finally:
            completion.cancel()
            with suppress(asyncio.CancelledError):
                await completion


def run_login(account_id):
    state = "complete"
    try:
        asyncio.run(asyncio.wait_for(authorize_account(account_id), timeout=600))
    except Exception:
        state = "failed"
    with STATE_LOCK:
        if LOGIN_CANCEL.is_set():
            state = "cancelled"
        LOGIN_STATES[account_id] = state
        if state == "complete":
            LAST_READ.pop(account_id, None)


def start_login(account_id):
    global ACTIVE_LOGIN
    with STATE_LOCK:
        if ACTIVE_LOGIN and not ACTIVE_LOGIN.done():
            return False
        LOGIN_CANCEL.clear()
        LOGIN_STATES[account_id] = "pending"
        ACTIVE_LOGIN = LOGIN_POOL.submit(run_login, account_id)
        return True


def command_output(*command):
    try:
        return subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


@lru_cache(maxsize=1)
def local_hostname():
    return command_output("/usr/sbin/scutil", "--get", "LocalHostName").lower()


def is_private_ipv4(ip):
    return any(ip in network for network in PRIVATE_NETWORKS)


def mobile_addresses(port):
    hostname = local_hostname()
    addresses = [f"http://{hostname}.local:{port}"] if hostname else []
    route = command_output("/sbin/route", "-n", "get", "default")
    interface = next((line.split()[-1] for line in route.splitlines() if line.strip().startswith("interface:")), None)
    ip = command_output("/usr/sbin/ipconfig", "getifaddr", interface) if interface else ""
    if ip:
        addresses.append(f"http://{ip}:{port}")
    return addresses


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, mime="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(body)

    def allowed_host(self):
        host, _, port = self.headers.get("Host", "").lower().partition(":")
        if port != str(self.server.server_port):
            return False
        if host in ("localhost", f"{local_hostname()}.local"):
            return True
        try:
            ip = ip_address(host)
            return ip.is_loopback or is_private_ipv4(ip)
        except ValueError:
            return False

    def authorized(self):
        provided = self.headers.get("Authorization", "").encode("utf-8")
        expected = f"Bearer {self.server.access_key}".encode("ascii")
        return secrets.compare_digest(provided, expected)

    def can_manage(self):
        host = self.headers.get("Host", "").lower()
        port = self.server.server_port
        return ip_address(self.client_address[0]).is_loopback and host in (
            f"127.0.0.1:{port}", f"localhost:{port}"
        )

    def do_POST(self):
        origin = f"http://{self.headers.get('Host', '').lower()}"
        if not self.can_manage() or self.headers.get("Origin") != origin:
            return self.reply(403, b"Forbidden")
        if not self.authorized():
            return self.reply(401, b"Unauthorized")
        if self.path == "/api/accounts":
            return self.create_account()
        parts = self.path.split("/")
        if len(parts) != 5 or parts[:3] != ["", "api", "accounts"]:
            return self.reply(404, b"Not found")
        account_id, action = parts[3:]
        if account_id not in {account["id"] for account in list_accounts()}:
            return self.reply(404, b"Not found")
        if action == "desktop":
            try:
                open_desktop(account_id)
            except (OSError, subprocess.SubprocessError):
                return self.reply(503, b"Could not activate Codex")
            return self.reply(200, b"Codex opened")
        if action == "login":
            if not CHROME.is_file():
                return self.reply(503, b"Chrome unavailable")
            if not start_login(account_id):
                return self.reply(409, b"Login in progress")
            return self.reply(202, b"Login requested")
        if action == "cancel-login":
            with STATE_LOCK:
                if LOGIN_STATES.get(account_id) == "pending":
                    LOGIN_CANCEL.set()
            return self.reply(200, b"Cancellation requested")
        if action != "open":
            return self.reply(404, b"Not found")
        try:
            open_chrome(account_id)
        except (OSError, subprocess.SubprocessError):
            return self.reply(503, b"Could not open Chrome")
        self.reply(200, b"ChatGPT opened")

    def create_account(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                return self.reply(400, b"Invalid request size")
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(size))
            name = data.get("name") if isinstance(data, dict) else None
            if not isinstance(name, str) or len(name.strip()) > 40:
                return self.reply(400, b"Invalid name")
        except (ValueError, TimeoutError):
            return self.reply(400, b"Invalid request")
        account = add_account(name.strip())
        self.reply(201, json.dumps(account).encode(), "application/json")

    def do_GET(self):
        peer = ip_address(self.client_address[0])
        if not (peer.is_loopback or is_private_ipv4(peer)) or not self.allowed_host():
            return self.reply(403, b"Forbidden")
        if self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            return self.reply(200, (ROOT / filename).read_bytes(), mime)
        if self.path not in ("/api/quota", "/api/quota?refresh=1"):
            return self.reply(404, b"Not found")
        if not self.authorized():
            return self.reply(401, b"Unauthorized")
        local = self.can_manage()
        accounts, refreshing = snapshot(force=self.path.endswith("?refresh=1"), local=local)
        data = {"accounts": accounts, "canManage": local, "refreshing": refreshing}
        if peer.is_loopback:
            data["mobileAddresses"] = mobile_addresses(self.server.server_port)
        self.reply(200, json.dumps(data).encode(), "application/json")


def install():
    installed = SUPPORT / "app"
    installed.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SUPPORT) as build:
        launcher = Path(build) / "codex-launcher"
        subprocess.run(["/usr/bin/swiftc", ROOT / "CodexLauncher.swift", "-o", launcher], check=True)
        os.replace(launcher, installed / launcher.name)
    for name in ("dashboard.py", *(asset[0] for asset in ASSETS.values())):
        shutil.copyfile(ROOT / name, installed / name)
    agents = Path.home() / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist_path = agents / f"{SERVICE_LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    launchctl = "/bin/launchctl"
    with plist_path.open("wb") as file:
        plistlib.dump({
            "Label": SERVICE_LABEL,
            "ProgramArguments": ["/usr/bin/python3", str(installed / "dashboard.py"), "serve"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ProcessType": "Background",
            "StandardErrorPath": str(SUPPORT / "service.log"),
        }, file)
    service = f"{domain}/{SERVICE_LABEL}"
    if subprocess.run([launchctl, "print", service], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode == 0:
        subprocess.run([launchctl, "kickstart", "-k", service], check=True)
    else:
        subprocess.run([launchctl, "bootstrap", domain, str(plist_path)], check=True)


def open_dashboard(key):
    # launchd may still be starting the local server on a first install.
    for _ in range(40):
        connection = HTTPConnection("127.0.0.1", PORT, timeout=1)
        try:
            connection.request("GET", "/api/quota")
            if connection.getresponse().status == 401:
                webbrowser.open(f"http://127.0.0.1:{PORT}/#key={key}")
                return
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(0.2)
    raise SystemExit("看板服务尚未就绪，请检查 18764 端口和 service.log，再运行安装脚本。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("serve", "open", "login-second", "install"))
    args = parser.parse_args()
    if not CODEX:
        parser.error("Codex CLI is required.")
    prepare()
    if args.mode == "install":
        install()
        return
    if args.mode == "login-second":
        print("请在浏览器登录第二个 ChatGPT 账号。若浏览器已有登录状态，请先确认所选账号。", flush=True)
        raise SystemExit(subprocess.call([CODEX, "login"], env=profile_env(SECOND_PROFILE), cwd=SUPPORT))
    key = access_key()
    if args.mode == "open":
        open_dashboard(key)
        return
    with ThreadingHTTPServer(("0.0.0.0", PORT), Handler) as server:
        server.access_key = key
        server.serve_forever()


if __name__ == "__main__":
    main()
