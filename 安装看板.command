#!/bin/zsh
set -eu
cd -- "${0:A:h}/dashboard"

if ! /usr/bin/xcrun --find swiftc >/dev/null 2>&1; then
  print -u2 '请先在终端运行 xcode-select --install，安装完成后再打开此脚本。'
  exit 1
fi

print '正在编译启动器并为当前用户安装 Codex 额度看板…'
/usr/bin/python3 dashboard.py install
exec /usr/bin/python3 dashboard.py open
