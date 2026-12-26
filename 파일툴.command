#!/bin/sh
# 더블 클릭하면 화면이 열린다. 터미널 창을 닫아도 앱은 남는다.
cd "$(dirname "$0")" || exit 1
nohup .venv/bin/python -m filetool.gui.app "$@" >/dev/null 2>&1 &
