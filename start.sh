#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

if [[ ! -x yt-dlp_linux ]]; then
  echo "yt-dlp_linux is missing; downloading the official binary..."
  ./setup.sh
fi

exec python3 server.py "$@"
