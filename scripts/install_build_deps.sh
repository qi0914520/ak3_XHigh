#!/usr/bin/env bash
# GitHub 托管 runner 已预装大部分依赖。仅在确有缺包时更新 apt 索引。
set -euo pipefail
missing=()
for pkg in "$@"; do
  if [[ $(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null) != installed ]]; then
    missing+=("$pkg")
  fi
done
if (( ${#missing[@]} )); then
  sudo apt-get update -qq
  sudo apt-get install -y --no-install-recommends "${missing[@]}"
fi
