# Codex Quota Dashboard

在一个页面里查看多个 Codex 账号的剩余额度、重置时间和倒计时。选好要用的账号，点「切换到 Codex」就能回到它在 Mac 上的客户端窗口。

![两个账号的 5 小时额度、每周额度和重置时间。图中使用演示数据。](images/01-overview.png)

## 在 Mac 上安装

需要 macOS、[Codex CLI](https://developers.openai.com/codex/cli/)、带 Codex 的 ChatGPT 桌面客户端，以及 Apple 命令行开发工具提供的 Swift 和 Python 3.9 或更高版本。连接额外账号和打开网页版还需要安装在「应用程序」中的 Google Chrome。

1. 如果缺少 Apple 命令行开发工具，在终端运行 `xcode-select --install`。用 `codex login status` 检查主账号的登录状态。新用户可以运行 `codex login`，选择 ChatGPT 登录。
2. 从 [Releases](https://github.com/demonlover911/codex-quota-dashboard/releases/latest) 下载 ZIP 并解压。首次使用双击 **安装看板.command**。也可在解压后的项目目录运行 `zsh ./安装看板.command`。
3. 浏览器会自动打开看板。以后双击 **打开额度看板.command** 即可。升级时用新版安装脚本重新安装。

看板通过 `~/.local/bin`、`/opt/homebrew/bin`、`/usr/local/bin` 等常用路径查找 `codex`。安装脚本在本机编译窗口启动器，向当前用户的 LaunchAgents 注册后台服务。登录 Mac 后服务会自动启动。

## 添加账号和切换窗口

主账号沿用 `~/.codex` 下的登录。第一次打开就能看到第二账号的位置。点「连接 Codex」并在弹出的 Chrome 窗口里登录。要添加更多账号，点右上角「添加账号」，给它取名，再完成连接。

- **切换到 Codex** 会启动对应账号的客户端，或者将已运行的窗口切到前台。每个额外账号使用独立的登录目录、设置和会话。第一次打开可能需要重新选择本地项目。登录有效期内可以直接来回切换。
- **打开 ChatGPT** 会打开独立的 Chrome 配置。第一次使用时请确认网页版登录的是对应账号。网页会话和客户端授权各自管理。

![添加工作室账号并打开对应的 Codex 窗口。图中使用演示数据。](images/02-switch.png)

## 在手机上查看

让 Mac 保持唤醒，手机和 Mac 连接同一可信 Wi-Fi。在 Mac 看板展开「在手机上打开」，将配对链接复制到自己的手机浏览器。如果网络禁止设备互访，手机将无法连接。Mac 本机可以在切换网络后继续查看，刷新额度需要联网。

手机可以查看账号名称、额度和时间。添加账号、登录和启动客户端只允许在本机操作。看板监听 IPv4 端口 `18764`，使用 HTTP 和访问码。配对链接包含访问码，请将它保存在自己的设备上。

![同一局域网内手机浏览器的只读视图。图中使用演示数据。](images/03-mobile.png)

## 数据和兼容性

- 本项目为独立开发的本地工具。Python 服务通过 [Codex App Server](https://developers.openai.com/codex/app-server) 的 `account/rateLimits/read` 读取用量。每个窗口显示剩余百分比，重置时间采用查看设备的时区。精确的剩余 Token 数无法从该接口获得。
- 页面可见时每分钟检查一次。手动刷新有 20 秒间隔。读取失败时请查看卡片上的上次读取时间。
- 账号授权由 Codex 管理。额外账号、浏览器配置、启动器、服务日志和配对码保存在 `~/Library/Application Support/CodexQuotaDashboard/`。这个目录包含私人登录数据，请勿上传或分享。
- 已在 ChatGPT 桌面版 26.1218.51550 和 Codex CLI 0.180.0 上验证双账号切换。启动器依赖当前 macOS 客户端的目录与进程锁约定，更新客户端后可能需要适配。

## 停用后台服务

在终端执行以下命令，停止当前用户的服务并移除自动启动配置。账号数据仍保存在本机。

```sh
launchctl bootout "gui/$(id -u)/local.codex-quota-dashboard"
rm -f "$HOME/Library/LaunchAgents/local.codex-quota-dashboard.plist"
```
