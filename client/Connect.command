#!/bin/bash
set -eu
umask 077
cd -P "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for py in python3 python3.14 python3.13 python3.12 python3.11; do
  if command -v "$py" >/dev/null && "$py" -I -c 'import sys;sys.exit(sys.version_info<(3,11))' 2>/dev/null; then
    exec "$py" -E -s -B ./soundbench_client.py install "$@"
  fi
done
echo "需要 Python 3.11 或更新版本，请安装后重试。" >&2
exit 1
