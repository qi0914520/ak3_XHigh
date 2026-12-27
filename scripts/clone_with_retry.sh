#!/usr/bin/env bash
# 仅供工作流在工作区根目录克隆依赖，目标目录由工作流指定。
set -euo pipefail

repository=$1
destination=$2
shift 2
tmp=$(mktemp -d .clone.XXXXXXXX)
trap 'rm -rf "$tmp"' EXIT
for attempt in 1 2 3 4 5; do
  echo "克隆 $repository（第 $attempt/5 次）..."
  if git clone "$@" "$repository" "$tmp/repo"; then
    mv -T "$tmp/repo" "$destination"
    exit 0
  else
    rc=$?
  fi
  # 每个任务使用独立目录。失败时清理残留，重试前错开矩阵任务。
  rm -rf "$tmp/repo"
  if (( attempt < 5 )); then
    delay=$((15 * (1 << (attempt - 1)) + RANDOM % 10))
    echo "::warning::克隆 $repository 失败（退出码 $rc），${delay} 秒后重试"
    sleep "$delay"
  fi
done
echo "::error::克隆 $repository 失败，已用尽 5 次尝试"
exit "$rc"
