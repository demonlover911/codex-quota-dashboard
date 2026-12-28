const byId = (id) => document.getElementById(id);
const refreshButton = byId("refresh");
const accounts = byId("accounts");
const notice = byId("notice");
const login = byId("login");
const addButton = byId("add-account");
const addDialog = byId("add-dialog");
const accountName = byId("account-name");
const accountFeedback = new Map();
let statusTimer;
let revealAccount;
let renderedAccounts;
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const percentFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const storageKey = "codex-quota-dashboard-key";
let key = new URLSearchParams(location.hash.slice(1)).get("key");
if (key) history.replaceState(null, "", location.pathname);

function storeKey(value) {
  try {
    if (value) localStorage.setItem(storageKey, value);
    else localStorage.removeItem(storageKey);
  } catch {
    // The current tab can still use the access code in private browsing.
  }
}

if (key) storeKey(key);
else {
  try { key = localStorage.getItem(storageKey); } catch { key = null; }
}

const stateLabels = {
  checking: "正在读取",
  login: "待登录",
  duplicate: "同一账号",
  ready: "已连接",
  stale: "上次记录",
  unavailable: "额度未提供",
  error: "读取失败",
};

function countdown(resetAt) {
  const minutes = Math.ceil((resetAt * 1000 - Date.now()) / 60000);
  if (minutes <= 0) return "重置时间已到 · 等待更新";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  if (days) return `约 ${days} 天 ${hours} 小时后`;
  if (hours) return `约 ${hours} 小时 ${minutes % 60} 分后`;
  return `约 ${minutes} 分钟后`;
}

function windowLabel(window) {
  if (window.duration === 300) return "5 小时额度";
  if (window.duration === 10080) return "每周额度";
  if (window.duration) return `${window.duration} 分钟额度`;
  return window.kind === "primary" ? "主要额度" : "附加额度";
}

function renderWindow(window) {
  const card = byId("window-template").content.cloneNode(true);
  card.querySelector("h3").textContent = windowLabel(window);
  const value = card.querySelector("strong");
  const progress = card.querySelector("progress");
  if (window.remaining === null) {
    value.textContent = "—";
    progress.hidden = true;
  } else {
    value.textContent = `${percentFormat.format(window.remaining)}%`;
    progress.value = window.remaining;
    progress.setAttribute("aria-label", `${windowLabel(window)}剩余百分比`);
    if (window.remaining <= 15) {
      value.classList.add("low");
      progress.classList.add("low");
    }
  }
  const time = card.querySelector("time");
  if (window.resetAt === null) {
    time.textContent = "重置时间未提供";
  } else {
    const date = new Date(window.resetAt * 1000);
    time.dateTime = date.toISOString();
    time.textContent = `重置 ${dateFormat.format(date)}`;
    const label = card.querySelector(".countdown");
    label.dataset.resetAt = window.resetAt;
    label.textContent = countdown(window.resetAt);
  }
  return card;
}

function dashboardPost(path, data) {
  const headers = { Authorization: `Bearer ${key}` };
  if (data) headers["Content-Type"] = "application/json";
  return fetch(path, {
    method: "POST", headers,
    body: data ? JSON.stringify(data) : undefined,
    signal: AbortSignal.timeout(15000),
  });
}

function accountAction(account, action, title, detail) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = title;
  button.dataset.action = action;
  if (action !== "desktop") button.className = "secondary";
  button.addEventListener("click", async () => {
    button.disabled = true;
    detail.textContent = "正在处理…";
    accountFeedback.delete(account.id);
    try {
      const response = await dashboardPost(`/api/accounts/${account.id}/${action}`);
      if (action === "desktop") {
        accountFeedback.set(account.id, response.ok
          ? `已打开「${account.name}」的 Codex 客户端。`
          : "未能切换到 Codex，请检查客户端是否已安装或正在启动。");
      } else if (response.status === 409) {
        accountFeedback.set(account.id, "另一个账号正在登录，请先完成或取消那次登录。");
      } else if (!response.ok) {
        accountFeedback.set(account.id, "未能打开 Chrome，请确认已安装 Chrome 后再试。");
      } else if (action === "open") {
        accountFeedback.set(account.id, "已打开专属 Chrome 窗口，首次使用请登录对应账号。");
      } else {
        accountFeedback.delete(account.id);
        clearTimeout(statusTimer);
        statusTimer = setTimeout(load, 300);
      }
    } catch {
      accountFeedback.set(account.id, "操作未完成，请重试。");
    } finally {
      button.disabled = false;
      detail.textContent = accountFeedback.get(account.id) || "正在更新登录状态…";
    }
  });
  return button;
}

function renderAccount(account, canManage) {
  const card = byId("account-template").content.cloneNode(true);
  card.querySelector("article").id = `account-${account.id}`;
  card.querySelector("h2").textContent = account.name;
  card.querySelector(".status").textContent = stateLabels[account.state];
  const descriptions = {
    checking: "正在向 Codex 查询额度。",
    login: "连接 Codex 后会显示额度。",
    duplicate: "这个账号已出现在看板上，请连接另一个账号。",
    unavailable: "Codex 暂时没有返回额度窗口。",
    error: "暂时无法连接 Codex。",
  };
  const detail = card.querySelector(".detail");
  const windows = card.querySelector(".windows");
  for (const window of account.windows || []) windows.append(renderWindow(window));
  if (account.state === "stale") {
    detail.textContent = `更新失败 · 上次读取 ${dateFormat.format(account.updatedAt * 1000)}`;
  } else if (account.state === "ready") {
    detail.textContent = `读取于 ${dateFormat.format(account.updatedAt * 1000)}`;
  } else {
    detail.textContent = descriptions[account.state] || "";
  }
  if (canManage) {
    const actions = card.querySelector(".account-actions");
    const feedback = document.createElement("p");
    feedback.className = "detail";
    feedback.setAttribute("role", "status");
    feedback.textContent = accountFeedback.get(account.id) || "";
    actions.hidden = false;
    if (["ready", "stale", "unavailable"].includes(account.state)) {
      actions.append(accountAction(account, "desktop", "切换到 Codex", feedback));
    }
    actions.append(accountAction(account, "open", "打开 ChatGPT", feedback));
    if (account.loginState === "pending") {
      actions.append(accountAction(account, "cancel-login", "取消登录", feedback));
      detail.textContent = "请在这个账号的 Chrome 窗口完成登录。";
    } else {
      if (["login", "duplicate", "error"].includes(account.state) || account.loginState === "failed") {
        actions.append(accountAction(account, "login", "连接 Codex", feedback));
      }
      if (account.loginState === "failed") detail.textContent = "登录未完成，可以重新连接。";
    }
    detail.after(feedback);
  }
  return card;
}

function renderPairing(addresses) {
  if (!addresses?.length) return;
  const links = byId("mobile-links");
  if (links.dataset.addresses === addresses.join(" ")) return;
  links.dataset.addresses = addresses.join(" ");
  links.replaceChildren();
  byId("mobile").hidden = false;
  byId("current-key").value = key;
  addresses.forEach((address, index) => {
    const entry = document.createElement("div");
    entry.className = "mobile-link";
    const label = document.createElement("label");
    const input = document.createElement("input");
    const controls = document.createElement("div");
    const button = document.createElement("button");
    label.textContent = index === 0 ? "手机配对链接" : "备用配对链接";
    label.htmlFor = input.id = `mobile-address-${index}`;
    input.readOnly = true;
    input.value = `${address}/#key=${key}`;
    button.type = "button";
    button.textContent = "复制链接";
    button.addEventListener("click", async () => {
      input.select();
      try {
        if (navigator.clipboard) await navigator.clipboard.writeText(input.value);
        else if (!document.execCommand("copy")) throw new Error("Copy unavailable");
        button.textContent = "已复制";
      } catch {
        button.textContent = "请手动复制";
      }
      setTimeout(() => { button.textContent = "复制链接"; }, 1600);
    });
    controls.append(input, button);
    entry.append(label, controls);
    links.append(entry);
  });
}

async function load(force = false) {
  clearTimeout(statusTimer);
  login.hidden = Boolean(key);
  if (!key) return;
  if (refreshButton.disabled) {
    statusTimer = setTimeout(() => load(force), 300);
    return;
  }
  refreshButton.hidden = false;
  refreshButton.disabled = true;
  notice.hidden = true;
  refreshButton.textContent = "读取中…";
  try {
    const response = await fetch(force ? "/api/quota?refresh=1" : "/api/quota", {
      headers: { Authorization: `Bearer ${key}` },
      signal: AbortSignal.timeout(25000),
    });
    if (response.status === 401) {
      key = null;
      renderedAccounts = null;
      storeKey(null);
      refreshButton.hidden = addButton.hidden = accounts.hidden = byId("mobile").hidden = byId("footnote").hidden = true;
      login.hidden = false;
      notice.textContent = "访问码无效，请重新输入。";
      notice.hidden = false;
      return;
    }
    if (!response.ok) throw new Error("Quota is unavailable");
    const data = await response.json();
    const signature = JSON.stringify([data.accounts, data.canManage]);
    if (signature !== renderedAccounts) {
      const focused = document.activeElement;
      const focusedAccount = focused.closest(".account")?.id;
      const focusedAction = focused.dataset.action;
      accounts.replaceChildren(...data.accounts.map((account) => renderAccount(account, data.canManage)));
      if (focusedAccount && focusedAction) {
        byId(focusedAccount)?.querySelector(`[data-action="${focusedAction}"]`)?.focus({ preventScroll: true });
      }
      renderedAccounts = signature;
    }
    accounts.hidden = byId("footnote").hidden = false;
    addButton.hidden = !data.canManage;
    if (revealAccount && byId(`account-${revealAccount}`)) {
      byId(`account-${revealAccount}`).scrollIntoView({ block: "nearest" });
      revealAccount = null;
    }
    renderPairing(data.mobileAddresses);
    if (data.refreshing) {
      clearTimeout(statusTimer);
      statusTimer = setTimeout(load, 1800);
    }
  } catch {
    notice.textContent = "暂时无法连接看板。请确认 Mac 正在运行，并与手机连接同一 Wi-Fi。";
    notice.hidden = false;
  } finally {
    refreshButton.textContent = "刷新额度";
    refreshButton.disabled = false;
  }
}

byId("pair-form").addEventListener("submit", (event) => {
  event.preventDefault();
  key = byId("pair-key").value.trim();
  storeKey(key);
  load();
});
addButton.addEventListener("click", () => {
  accountName.value = "";
  byId("add-error").hidden = true;
  addDialog.showModal();
  accountName.focus();
});
byId("cancel-add").addEventListener("click", () => addDialog.close());
byId("add-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = byId("add-error");
  const submit = byId("save-account");
  submit.disabled = true;
  error.hidden = true;
  try {
    const response = await dashboardPost("/api/accounts", { name: accountName.value.trim() });
    if (!response.ok) throw new Error("Could not add account");
    revealAccount = (await response.json()).id;
    addDialog.close();
    load();
  } catch {
    error.textContent = "添加失败，请稍后重试。";
    error.hidden = false;
  } finally {
    submit.disabled = false;
  }
});
refreshButton.addEventListener("click", () => load(true));
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
setInterval(() => {
  for (const label of accounts.querySelectorAll("[data-reset-at]")) {
    label.textContent = countdown(Number(label.dataset.resetAt));
  }
  if (!document.hidden) load();
}, 60000);
load();
