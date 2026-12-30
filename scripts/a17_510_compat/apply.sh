#!/usr/bin/env bash
# 应用 android12-5.10 的 Android 17 系统兼容补丁栈：
#   1. epoll_pwait2 系统调用（64 位 + 32 位 compat，修复 SystemUI RenderThread Looper POLL_ERROR 闪退）
#   2. sys_newuname 定向伪装 5.15.205（绕过 Android 17 26Q4+ NetBpfLoad/uprobestats 5.10 版本拦截）
#   3. BPF get_netns_cookie (CGROUP_SOCKOPT / SOCK_OPS / SK_MSG)、SO_NETNS_COOKIE 与 CGROUP_INET{4,6}_BIND [0,3] 特权端口放行
#   4. tracing: trace_marker{,_raw} stream_open()（修复 Android 17 11 月补丁后 Native Zygote FD 校验崩溃）
#   5. SELinux AOSP 5.10 回移（unknown xperms / functionfs / securityfs genfscon）
#
# 用法: bash scripts/a17_510_compat/apply.sh [kernel-common-dir]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KERNEL_COMMON="${1:-.}"

python3 "$SCRIPT_DIR/apply.py" "$KERNEL_COMMON"
