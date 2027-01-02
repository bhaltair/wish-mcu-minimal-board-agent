#!/usr/bin/env sh
# macOS / Linux 薄包装：./wish.sh "需求" --eprj3 out/board --react 2
exec python3 "$(dirname "$0")/wish.py" "$@"
