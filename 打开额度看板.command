#!/bin/zsh
cd -- "${0:A:h}/dashboard" || exit 1
exec /usr/bin/python3 dashboard.py open
