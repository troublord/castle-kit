#!/usr/bin/env bash
# 讓 venv 與系統 python3 都能 import castle：在兩邊的 site-packages 放 castle-kit.pth 指向這個 repo 的 lib/。
# 新主機還原、重建 venv 之後跑一次；重複跑沒關係。
set -eu
LIB="$(cd "$(dirname "$0")" && pwd)"
for py in "$LIB/../venv/bin/python" python3; do
  if [ "$py" = python3 ]; then site="$(python3 -m site --user-site)"; else [ -x "$py" ] || continue; site="$("$py" -c "import sysconfig; print(sysconfig.get_paths()[\"purelib\"])")"; fi
  mkdir -p "$site" && echo "$LIB" > "$site/castle-kit.pth" && echo "$site/castle-kit.pth → $LIB"
done
