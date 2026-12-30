#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Android 17 compatibility patcher for android12-5.10 GKI kernels.

Applies KMI-safe Android 17 backports across all android12-5.10 sublevels
(5.10.43 through 5.10.276+ LTS), skipping items already merged in newer LTS
trees and asserting every required symbol/hook is present afterward:

1. epoll_pwait2 syscall (#441, 64-bit + 32-bit compat):
   Fixes Android 17 RenderThread / Looper POLL_ERROR crash-loop in SystemUI.
   Backport of upstream Linux 5.11 commits:
     - epoll: convert internal api to timespec64
     - epoll: add syscall epoll_pwait2
     - epoll: wire up syscall epoll_pwait2
     - epoll: fix compat syscall wire up of epoll_pwait2
2. Targeted sys_newuname release override ("5.15.205") for Android 17 BPF and
   uprobestats loaders (bpfloader, netbpfload, netd, uprobestats*,
   UprobeStatsBpf*) to pass Android 17 26Q4+ >= 5.15 kernel version gates.
3. KMI-safe BPF Android 17 / 5.15 backports:
     - bpf_get_netns_cookie in BPF_PROG_TYPE_CGROUP_SOCKOPT (kernel/bpf/cgroup.c)
     - bpf_get_netns_cookie in BPF_PROG_TYPE_SOCK_OPS & SK_MSG (net/core/filter.c)
     - SO_NETNS_COOKIE getsockopt on older <= 5.10.160 trees (net/core/sock.c)
     - BPF_CGROUP_INET{4,6}_BIND return range [0, 3] & CAP_NET_BIND_SERVICE bypass
       (upstream 4ac06a1e013c: "bpf: Allow rewriting to ports under
       ip_unprivileged_port_start"), keeping __cgroup_bpf_run_filter_sock_addr
       EXPORT_SYMBOL signature intact for GKI KMI compatibility.
4. Tracing trace_marker{,_raw} stream_open() backport (AOSP #4515052):
   Prevents Native Zygote FD-offset audit failures on Android 17 Nov+ patches.
5. SELinux AOSP android12-5.10 backports:
     - ignore unknown extended permissions (AOSP #3451971, <= 5.10.226)
     - enable per-file labeling for functionfs (AOSP #3770051, <= 5.10.237)
     - enable genfscon labeling for securityfs (AOSP #4230058, <= 5.10.257)

Usage: python3 apply.py <kernel-common-dir>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


class PatchError(RuntimeError):
    pass


def read_text(path: Path) -> str:
    if not path.is_file():
        raise PatchError(f"缺少目标源文件: {path}")
    return path.read_text(encoding="utf-8", errors="surrogateescape")


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", errors="surrogateescape")


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise PatchError(f"[{label}] 锚点匹配数异常（期望 1，实际 {count}）")
    return text.replace(old, new, 1)


def replace_regex_once(
    text: str, pattern: str, repl: str, label: str, flags: int = re.MULTILINE
) -> str:
    new_text, count = re.subn(pattern, repl, text, flags=flags)
    if count != 1:
        raise PatchError(f"[{label}] 正则锚点匹配数异常（期望 1，实际 {count}）")
    return new_text


# ---------------------------------------------------------------------------
# 1. epoll_pwait2 (#441, 64-bit + compat)
# ---------------------------------------------------------------------------

def patch_eventpoll_c(root: Path) -> None:
    path = root / "fs/eventpoll.c"
    text = read_text(path)
    if "SYSCALL_DEFINE6(epoll_pwait2" in text and "COMPAT_SYSCALL_DEFINE6(epoll_pwait2" in text:
        print("[a17-5.10] fs/eventpoll.c: epoll_pwait2 已存在，跳过")
        return

    # 1a. ep_set_mstimeout -> ep_timeout_to_timespec
    old_mstimeout = (
        "static inline struct timespec64 ep_set_mstimeout(long ms)\n"
        "{\n"
        "\tstruct timespec64 now, ts = {\n"
        "\t\t.tv_sec = ms / MSEC_PER_SEC,\n"
        "\t\t.tv_nsec = NSEC_PER_MSEC * (ms % MSEC_PER_SEC),\n"
        "\t};\n"
        "\n"
        "\tktime_get_ts64(&now);\n"
        "\treturn timespec64_add_safe(now, ts);\n"
        "}"
    )
    new_mstimeout = (
        "static struct timespec64 *ep_timeout_to_timespec(struct timespec64 *to, long ms)\n"
        "{\n"
        "\tstruct timespec64 now;\n"
        "\n"
        "\tif (ms < 0)\n"
        "\t\treturn NULL;\n"
        "\n"
        "\tif (!ms) {\n"
        "\t\tto->tv_sec = 0;\n"
        "\t\tto->tv_nsec = 0;\n"
        "\t\treturn to;\n"
        "\t}\n"
        "\n"
        "\tto->tv_sec = ms / MSEC_PER_SEC;\n"
        "\tto->tv_nsec = NSEC_PER_MSEC * (ms % MSEC_PER_SEC);\n"
        "\n"
        "\tktime_get_ts64(&now);\n"
        "\t*to = timespec64_add_safe(now, *to);\n"
        "\treturn to;\n"
        "}"
    )
    text = replace_once(text, old_mstimeout, new_mstimeout, "eventpoll.c:ep_set_mstimeout")

    # 1b. ep_poll signature & timeout branch
    old_ep_poll_sig = (
        "static int ep_poll(struct eventpoll *ep, struct epoll_event __user *events,\n"
        "\t\t   int maxevents, long timeout)"
    )
    new_ep_poll_sig = (
        "static int ep_poll(struct eventpoll *ep, struct epoll_event __user *events,\n"
        "\t\t   int maxevents, struct timespec64 *timeout)"
    )
    text = replace_once(text, old_ep_poll_sig, new_ep_poll_sig, "eventpoll.c:ep_poll_sig")

    old_ep_poll_timeout = (
        "\tif (timeout > 0) {\n"
        "\t\tstruct timespec64 end_time = ep_set_mstimeout(timeout);\n"
        "\n"
        "\t\tslack = select_estimate_accuracy(&end_time);\n"
        "\t\tto = &expires;\n"
        "\t\t*to = timespec64_to_ktime(end_time);\n"
        "\t} else if (timeout == 0) {"
    )
    new_ep_poll_timeout = (
        "\tif (timeout && (timeout->tv_sec | timeout->tv_nsec)) {\n"
        "\t\tslack = select_estimate_accuracy(timeout);\n"
        "\t\tto = &expires;\n"
        "\t\t*to = timespec64_to_ktime(*timeout);\n"
        "\t} else if (timeout) {"
    )
    text = replace_once(
        text, old_ep_poll_timeout, new_ep_poll_timeout, "eventpoll.c:ep_poll_timeout"
    )

    # 1c. do_epoll_wait + epoll_wait + epoll_pwait + epoll_pwait2 + compat
    old_syscalls = (
        "static int do_epoll_wait(int epfd, struct epoll_event __user *events,\n"
        "\t\t\t int maxevents, int timeout)\n"
        "{\n"
        "\tint error;\n"
        "\tstruct fd f;\n"
        "\tstruct eventpoll *ep;\n"
        "\n"
        "\t/* The maximum number of event must be greater than zero */\n"
        "\tif (maxevents <= 0 || maxevents > EP_MAX_EVENTS)\n"
        "\t\treturn -EINVAL;\n"
        "\n"
        "\t/* Verify that the area passed by the user is writeable */\n"
        "\tif (!access_ok(events, maxevents * sizeof(struct epoll_event)))\n"
        "\t\treturn -EFAULT;\n"
        "\n"
        "\t/* Get the \"struct file *\" for the eventpoll file */\n"
        "\tf = fdget(epfd);\n"
        "\tif (!f.file)\n"
        "\t\treturn -EBADF;\n"
        "\n"
        "\t/*\n"
        "\t * We have to check that the file structure underneath the fd\n"
        "\t * the user passed to us _is_ an eventpoll file.\n"
        "\t */\n"
        "\terror = -EINVAL;\n"
        "\tif (!is_file_epoll(f.file))\n"
        "\t\tgoto error_fput;\n"
        "\n"
        "\t/*\n"
        "\t * At this point it is safe to assume that the \"private_data\" contains\n"
        "\t * our own data structure.\n"
        "\t */\n"
        "\tep = f.file->private_data;\n"
        "\n"
        "\t/* Time to fish for events ... */\n"
        "\terror = ep_poll(ep, events, maxevents, timeout);\n"
        "\n"
        "error_fput:\n"
        "\tfdput(f);\n"
        "\treturn error;\n"
        "}\n"
        "\n"
        "SYSCALL_DEFINE4(epoll_wait, int, epfd, struct epoll_event __user *, events,\n"
        "\t\tint, maxevents, int, timeout)\n"
        "{\n"
        "\treturn do_epoll_wait(epfd, events, maxevents, timeout);\n"
        "}\n"
        "\n"
        "/*\n"
        " * Implement the event wait interface for the eventpoll file. It is the kernel\n"
        " * part of the user space epoll_pwait(2).\n"
        " */\n"
        "SYSCALL_DEFINE6(epoll_pwait, int, epfd, struct epoll_event __user *, events,\n"
        "\t\tint, maxevents, int, timeout, const sigset_t __user *, sigmask,\n"
        "\t\tsize_t, sigsetsize)\n"
        "{\n"
        "\tint error;\n"
        "\n"
        "\t/*\n"
        "\t * If the caller wants a certain signal mask to be set during the wait,\n"
        "\t * we apply it here.\n"
        "\t */\n"
        "\terror = set_user_sigmask(sigmask, sigsetsize);\n"
        "\tif (error)\n"
        "\t\treturn error;\n"
        "\n"
        "\terror = do_epoll_wait(epfd, events, maxevents, timeout);\n"
        "\trestore_saved_sigmask_unless(error == -EINTR);\n"
        "\n"
        "\treturn error;\n"
        "}\n"
        "\n"
        "#ifdef CONFIG_COMPAT\n"
        "COMPAT_SYSCALL_DEFINE6(epoll_pwait, int, epfd,\n"
        "\t\t\tstruct epoll_event __user *, events,\n"
        "\t\t\tint, maxevents, int, timeout,\n"
        "\t\t\tconst compat_sigset_t __user *, sigmask,\n"
        "\t\t\tcompat_size_t, sigsetsize)\n"
        "{\n"
        "\tlong err;\n"
        "\n"
        "\t/*\n"
        "\t * If the caller wants a certain signal mask to be set during the wait,\n"
        "\t * we apply it here.\n"
        "\t */\n"
        "\terr = set_compat_user_sigmask(sigmask, sigsetsize);\n"
        "\tif (err)\n"
        "\t\treturn err;\n"
        "\n"
        "\terr = do_epoll_wait(epfd, events, maxevents, timeout);\n"
        "\trestore_saved_sigmask_unless(err == -EINTR);\n"
        "\n"
        "\treturn err;\n"
        "}\n"
        "#endif"
    )
    new_syscalls = (
        "static int do_epoll_wait(int epfd, struct epoll_event __user *events,\n"
        "\t\t\t int maxevents, struct timespec64 *to)\n"
        "{\n"
        "\tint error;\n"
        "\tstruct fd f;\n"
        "\tstruct eventpoll *ep;\n"
        "\n"
        "\t/* The maximum number of event must be greater than zero */\n"
        "\tif (maxevents <= 0 || maxevents > EP_MAX_EVENTS)\n"
        "\t\treturn -EINVAL;\n"
        "\n"
        "\t/* Verify that the area passed by the user is writeable */\n"
        "\tif (!access_ok(events, maxevents * sizeof(struct epoll_event)))\n"
        "\t\treturn -EFAULT;\n"
        "\n"
        "\t/* Get the \"struct file *\" for the eventpoll file */\n"
        "\tf = fdget(epfd);\n"
        "\tif (!f.file)\n"
        "\t\treturn -EBADF;\n"
        "\n"
        "\t/*\n"
        "\t * We have to check that the file structure underneath the fd\n"
        "\t * the user passed to us _is_ an eventpoll file.\n"
        "\t */\n"
        "\terror = -EINVAL;\n"
        "\tif (!is_file_epoll(f.file))\n"
        "\t\tgoto error_fput;\n"
        "\n"
        "\t/*\n"
        "\t * At this point it is safe to assume that the \"private_data\" contains\n"
        "\t * our own data structure.\n"
        "\t */\n"
        "\tep = f.file->private_data;\n"
        "\n"
        "\t/* Time to fish for events ... */\n"
        "\terror = ep_poll(ep, events, maxevents, to);\n"
        "\n"
        "error_fput:\n"
        "\tfdput(f);\n"
        "\treturn error;\n"
        "}\n"
        "\n"
        "SYSCALL_DEFINE4(epoll_wait, int, epfd, struct epoll_event __user *, events,\n"
        "\t\tint, maxevents, int, timeout)\n"
        "{\n"
        "\tstruct timespec64 to;\n"
        "\n"
        "\treturn do_epoll_wait(epfd, events, maxevents,\n"
        "\t\t\t     ep_timeout_to_timespec(&to, timeout));\n"
        "}\n"
        "\n"
        "/*\n"
        " * Implement the event wait interface for the eventpoll file. It is the kernel\n"
        " * part of the user space epoll_pwait(2).\n"
        " */\n"
        "static int do_epoll_pwait(int epfd, struct epoll_event __user *events,\n"
        "\t\t\t  int maxevents, struct timespec64 *to,\n"
        "\t\t\t  const sigset_t __user *sigmask, size_t sigsetsize)\n"
        "{\n"
        "\tint error;\n"
        "\n"
        "\t/*\n"
        "\t * If the caller wants a certain signal mask to be set during the wait,\n"
        "\t * we apply it here.\n"
        "\t */\n"
        "\terror = set_user_sigmask(sigmask, sigsetsize);\n"
        "\tif (error)\n"
        "\t\treturn error;\n"
        "\n"
        "\terror = do_epoll_wait(epfd, events, maxevents, to);\n"
        "\n"
        "\trestore_saved_sigmask_unless(error == -EINTR);\n"
        "\n"
        "\treturn error;\n"
        "}\n"
        "\n"
        "SYSCALL_DEFINE6(epoll_pwait, int, epfd, struct epoll_event __user *, events,\n"
        "\t\tint, maxevents, int, timeout, const sigset_t __user *, sigmask,\n"
        "\t\tsize_t, sigsetsize)\n"
        "{\n"
        "\tstruct timespec64 to;\n"
        "\n"
        "\treturn do_epoll_pwait(epfd, events, maxevents,\n"
        "\t\t\t      ep_timeout_to_timespec(&to, timeout),\n"
        "\t\t\t      sigmask, sigsetsize);\n"
        "}\n"
        "\n"
        "SYSCALL_DEFINE6(epoll_pwait2, int, epfd, struct epoll_event __user *, events,\n"
        "\t\tint, maxevents, const struct __kernel_timespec __user *, timeout,\n"
        "\t\tconst sigset_t __user *, sigmask, size_t, sigsetsize)\n"
        "{\n"
        "\tstruct timespec64 ts, *to = NULL;\n"
        "\n"
        "\tif (timeout) {\n"
        "\t\tif (get_timespec64(&ts, timeout))\n"
        "\t\t\treturn -EFAULT;\n"
        "\t\tto = &ts;\n"
        "\t\tif (poll_select_set_timeout(to, ts.tv_sec, ts.tv_nsec))\n"
        "\t\t\treturn -EINVAL;\n"
        "\t}\n"
        "\n"
        "\treturn do_epoll_pwait(epfd, events, maxevents, to,\n"
        "\t\t\t      sigmask, sigsetsize);\n"
        "}\n"
        "\n"
        "#ifdef CONFIG_COMPAT\n"
        "static int do_compat_epoll_pwait(int epfd, struct epoll_event __user *events,\n"
        "\t\t\t\t int maxevents, struct timespec64 *timeout,\n"
        "\t\t\t\t const compat_sigset_t __user *sigmask,\n"
        "\t\t\t\t compat_size_t sigsetsize)\n"
        "{\n"
        "\tlong err;\n"
        "\n"
        "\t/*\n"
        "\t * If the caller wants a certain signal mask to be set during the wait,\n"
        "\t * we apply it here.\n"
        "\t */\n"
        "\terr = set_compat_user_sigmask(sigmask, sigsetsize);\n"
        "\tif (err)\n"
        "\t\treturn err;\n"
        "\n"
        "\terr = do_epoll_wait(epfd, events, maxevents, timeout);\n"
        "\n"
        "\trestore_saved_sigmask_unless(err == -EINTR);\n"
        "\n"
        "\treturn err;\n"
        "}\n"
        "\n"
        "COMPAT_SYSCALL_DEFINE6(epoll_pwait, int, epfd,\n"
        "\t\t       struct epoll_event __user *, events,\n"
        "\t\t       int, maxevents, int, timeout,\n"
        "\t\t       const compat_sigset_t __user *, sigmask,\n"
        "\t\t       compat_size_t, sigsetsize)\n"
        "{\n"
        "\tstruct timespec64 to;\n"
        "\n"
        "\treturn do_compat_epoll_pwait(epfd, events, maxevents,\n"
        "\t\t\t\t     ep_timeout_to_timespec(&to, timeout),\n"
        "\t\t\t\t     sigmask, sigsetsize);\n"
        "}\n"
        "\n"
        "COMPAT_SYSCALL_DEFINE6(epoll_pwait2, int, epfd,\n"
        "\t\t       struct epoll_event __user *, events,\n"
        "\t\t       int, maxevents,\n"
        "\t\t       const struct __kernel_timespec __user *, timeout,\n"
        "\t\t       const compat_sigset_t __user *, sigmask,\n"
        "\t\t       compat_size_t, sigsetsize)\n"
        "{\n"
        "\tstruct timespec64 ts, *to = NULL;\n"
        "\n"
        "\tif (timeout) {\n"
        "\t\tif (get_timespec64(&ts, timeout))\n"
        "\t\t\treturn -EFAULT;\n"
        "\t\tto = &ts;\n"
        "\t\tif (poll_select_set_timeout(to, ts.tv_sec, ts.tv_nsec))\n"
        "\t\t\treturn -EINVAL;\n"
        "\t}\n"
        "\n"
        "\treturn do_compat_epoll_pwait(epfd, events, maxevents, to,\n"
        "\t\t\t\t     sigmask, sigsetsize);\n"
        "}\n"
        "#endif"
    )
    text = replace_once(text, old_syscalls, new_syscalls, "eventpoll.c:syscalls")
    write_text(path, text)
    print("[a17-5.10] fs/eventpoll.c: 已回移 timespec64 + epoll_pwait2 (64/compat)")


def patch_epoll_pwait2_wiring(root: Path) -> None:
    # 1. include/uapi/asm-generic/unistd.h
    u_gen = root / "include/uapi/asm-generic/unistd.h"
    text = read_text(u_gen)
    if "__NR_epoll_pwait2" not in text:
        anchor = "#define __NR_process_madvise 440\n__SYSCALL(__NR_process_madvise, sys_process_madvise)"
        replacement = (
            anchor
            + "\n#define __NR_epoll_pwait2 441\n"
            + "__SC_COMP(__NR_epoll_pwait2, sys_epoll_pwait2, compat_sys_epoll_pwait2)"
        )
        text = replace_once(text, anchor, replacement, "uapi/asm-generic/unistd.h")
        # 5.10.43 等早期子版本尚未合入 process_mrelease(448)，__NR_syscalls 仍是 441，
        # 必须抬升到至少 442，否则 sys_call_table[441] 编译越界。
        m = re.search(r"^(#define\s+__NR_syscalls\s+)(\d+)\b", text, re.MULTILINE)
        if not m:
            raise PatchError("[uapi/asm-generic/unistd.h] 未找到 __NR_syscalls 定义")
        if int(m.group(2)) < 442:
            text = text[: m.start(2)] + "442" + text[m.end(2) :]
        write_text(u_gen, text)
        print("[a17-5.10] include/uapi/asm-generic/unistd.h: 已接入 __NR_epoll_pwait2 (441)")
    else:
        print("[a17-5.10] include/uapi/asm-generic/unistd.h: __NR_epoll_pwait2 已存在，跳过")

    # 2. arch/arm64/include/asm/unistd32.h (含 compat 修正)
    u32 = root / "arch/arm64/include/asm/unistd32.h"
    text = read_text(u32)
    if "__NR_epoll_pwait2" not in text:
        anchor = "#define __NR_process_madvise 440\n__SYSCALL(__NR_process_madvise, sys_process_madvise)"
        replacement = (
            anchor
            + "\n#define __NR_epoll_pwait2 441\n"
            + "__SYSCALL(__NR_epoll_pwait2, compat_sys_epoll_pwait2)"
        )
        text = replace_once(text, anchor, replacement, "arm64/unistd32.h")
        write_text(u32, text)
        print("[a17-5.10] arch/arm64/include/asm/unistd32.h: 已接入 compat_sys_epoll_pwait2 (441)")
    elif "__SYSCALL(__NR_epoll_pwait2, sys_epoll_pwait2)" in text:
        text = text.replace(
            "__SYSCALL(__NR_epoll_pwait2, sys_epoll_pwait2)",
            "__SYSCALL(__NR_epoll_pwait2, compat_sys_epoll_pwait2)",
            1,
        )
        write_text(u32, text)
        print("[a17-5.10] arch/arm64/include/asm/unistd32.h: 已修正 compat_sys_epoll_pwait2 绑定")
    else:
        print("[a17-5.10] arch/arm64/include/asm/unistd32.h: 已存在，跳过")

    # 3. arch/arm64/include/asm/unistd.h (__NR_compat_syscalls >= 442 for 5.10.43)
    u64 = root / "arch/arm64/include/asm/unistd.h"
    text = read_text(u64)
    m = re.search(r"^(#define\s+__NR_compat_syscalls\s+)(\d+)\b", text, re.MULTILINE)
    if not m:
        raise PatchError("[arm64/unistd.h] 未找到 __NR_compat_syscalls 定义")
    if int(m.group(2)) < 442:
        text = text[: m.start(2)] + "442" + text[m.end(2) :]
        write_text(u64, text)
        print("[a17-5.10] arch/arm64/include/asm/unistd.h: 已将 __NR_compat_syscalls 抬升至 442")

    # 4. include/linux/syscalls.h
    sysh = root / "include/linux/syscalls.h"
    text = read_text(sysh)
    if "sys_epoll_pwait2(" not in text:
        anchor = (
            "asmlinkage long sys_epoll_pwait(int epfd, struct epoll_event __user *events,\n"
            "\t\t\t\tint maxevents, int timeout,\n"
            "\t\t\t\tconst sigset_t __user *sigmask,\n"
            "\t\t\t\tsize_t sigsetsize);"
        )
        replacement = (
            anchor
            + "\nasmlinkage long sys_epoll_pwait2(int epfd, struct epoll_event __user *events,\n"
            "\t\t\t\t int maxevents,\n"
            "\t\t\t\t const struct __kernel_timespec __user *timeout,\n"
            "\t\t\t\t const sigset_t __user *sigmask,\n"
            "\t\t\t\t size_t sigsetsize);"
        )
        text = replace_once(text, anchor, replacement, "include/linux/syscalls.h")
        write_text(sysh, text)
        print("[a17-5.10] include/linux/syscalls.h: 已声明 sys_epoll_pwait2")
    else:
        print("[a17-5.10] include/linux/syscalls.h: sys_epoll_pwait2 已存在，跳过")

    # 5. include/linux/compat.h
    comph = root / "include/linux/compat.h"
    text = read_text(comph)
    if "compat_sys_epoll_pwait2(" not in text:
        anchor = (
            "asmlinkage long compat_sys_epoll_pwait(int epfd,\n"
            "\t\t\tstruct epoll_event __user *events,\n"
            "\t\t\tint maxevents, int timeout,\n"
            "\t\t\tconst compat_sigset_t __user *sigmask,\n"
            "\t\t\tcompat_size_t sigsetsize);"
        )
        replacement = (
            anchor
            + "\nasmlinkage long compat_sys_epoll_pwait2(int epfd,\n"
            "\t\t\tstruct epoll_event __user *events,\n"
            "\t\t\tint maxevents,\n"
            "\t\t\tconst struct __kernel_timespec __user *timeout,\n"
            "\t\t\tconst compat_sigset_t __user *sigmask,\n"
            "\t\t\tcompat_size_t sigsetsize);"
        )
        text = replace_once(text, anchor, replacement, "include/linux/compat.h")
        write_text(comph, text)
        print("[a17-5.10] include/linux/compat.h: 已声明 compat_sys_epoll_pwait2")
    else:
        print("[a17-5.10] include/linux/compat.h: compat_sys_epoll_pwait2 已存在，跳过")

    # 6. kernel/sys_ni.c
    sysni = root / "kernel/sys_ni.c"
    text = read_text(sysni)
    if "COND_SYSCALL(epoll_pwait2)" not in text:
        anchor = "COND_SYSCALL(epoll_pwait);\nCOND_SYSCALL_COMPAT(epoll_pwait);"
        replacement = (
            anchor
            + "\nCOND_SYSCALL(epoll_pwait2);\nCOND_SYSCALL_COMPAT(epoll_pwait2);"
        )
        text = replace_once(text, anchor, replacement, "kernel/sys_ni.c")
        write_text(sysni, text)
        print("[a17-5.10] kernel/sys_ni.c: 已登记 COND_SYSCALL[_COMPAT](epoll_pwait2)")
    else:
        print("[a17-5.10] kernel/sys_ni.c: epoll_pwait2 已存在，跳过")


# ---------------------------------------------------------------------------
# 2. Targeted sys_newuname release override ("5.15.205") for A17 BPF/uprobe
# ---------------------------------------------------------------------------

UNAME_SPOOF_MARKER = "/* A17-5.10: netbpfload/uprobestats targeted uname release */"


def patch_sys_newuname(root: Path) -> None:
    path = root / "kernel/sys.c"
    text = read_text(path)
    if UNAME_SPOOF_MARKER in text:
        print("[a17-5.10] kernel/sys.c: 定向 uname 版本伪装已存在，跳过")
        return

    if "#include <linux/string.h>" not in text:
        text = replace_once(
            text,
            "#include <linux/utsname.h>\n",
            "#include <linux/utsname.h>\n#include <linux/string.h>\n",
            "kernel/sys.c:include_string",
        )

    # 精确锚定在 SYSCALL_DEFINE1(newuname, ...) 内部的 up_read(&uts_sem) 与
    # copy_to_user(name, &tmp, sizeof(tmp)) 之间，兼容是否已打 SUSFS 补丁。
    pattern = (
        r"(SYSCALL_DEFINE1\(newuname,\s*struct new_utsname __user \*,\s*name\)\s*\{"
        r"[\s\S]*?\tup_read\(&uts_sem\);\n)"
        r"(\tif \(copy_to_user\(name, &tmp, sizeof\(tmp\)\)\))"
    )
    inject = (
        f"\t{UNAME_SPOOF_MARKER}\n"
        "\tif (!strcmp(current->comm, \"bpfloader\") ||\n"
        "\t    !strcmp(current->comm, \"netbpfload\") ||\n"
        "\t    !strcmp(current->comm, \"netd\") ||\n"
        "\t    !strncmp(current->comm, \"uprobestats\", 11) ||\n"
        "\t    !strncmp(current->comm, \"UprobeStatsBpf\", 14))\n"
        "\t\tstrscpy(tmp.release, \"5.15.205\", sizeof(tmp.release));\n"
    )
    text = replace_regex_once(
        text, pattern, r"\1" + inject + r"\2", "kernel/sys.c:newuname"
    )
    write_text(path, text)
    print("[a17-5.10] kernel/sys.c: 已注入 BPF/uprobestats 定向 uname 伪装 (5.15.205)")


# ---------------------------------------------------------------------------
# 3. BPF netns cookie helpers + SO_NETNS_COOKIE (KMI-safe)
# ---------------------------------------------------------------------------

def patch_bpf_netns_cookie(root: Path) -> None:
    # 3a. net/core/filter.c: expose __bpf_get_netns_cookie + add sock_ops & sk_msg
    filt = root / "net/core/filter.c"
    text = read_text(filt)
    changed_filt = False

    if "u64 __bpf_get_netns_cookie(struct sock *sk);\n" not in text:
        text = replace_once(
            text,
            "static u64 __bpf_get_netns_cookie(struct sock *sk)\n",
            "u64 __bpf_get_netns_cookie(struct sock *sk);\n"
            "u64 __bpf_get_netns_cookie(struct sock *sk)\n",
            "net/core/filter.c:export_netns_cookie",
        )
        changed_filt = True

    if "bpf_get_netns_cookie_sock_ops_proto" not in text:
        anchor = (
            "static const struct bpf_func_proto bpf_get_netns_cookie_sock_addr_proto = {\n"
            "\t.func\t\t= bpf_get_netns_cookie_sock_addr,\n"
            "\t.gpl_only\t= false,\n"
            "\t.ret_type\t= RET_INTEGER,\n"
            "\t.arg1_type\t= ARG_PTR_TO_CTX_OR_NULL,\n"
            "};"
        )
        addition = (
            "\n\nBPF_CALL_1(bpf_get_netns_cookie_sock_ops, struct bpf_sock_ops_kern *, ctx)\n"
            "{\n"
            "\treturn __bpf_get_netns_cookie(ctx ? ctx->sk : NULL);\n"
            "}\n\n"
            "static const struct bpf_func_proto bpf_get_netns_cookie_sock_ops_proto = {\n"
            "\t.func\t\t= bpf_get_netns_cookie_sock_ops,\n"
            "\t.gpl_only\t= false,\n"
            "\t.ret_type\t= RET_INTEGER,\n"
            "\t.arg1_type\t= ARG_PTR_TO_CTX_OR_NULL,\n"
            "};"
        )
        text = replace_once(
            text, anchor, anchor + addition, "net/core/filter.c:define_sock_ops_cookie"
        )
        text = replace_regex_once(
            text,
            r"(sock_ops_func_proto\(enum bpf_func_id func_id, const struct bpf_prog \*prog\)"
            r"[\s\S]*?case BPF_FUNC_sk_storage_delete:\n"
            r"\t\treturn &bpf_sk_storage_delete_proto;\n)",
            r"\1\tcase BPF_FUNC_get_netns_cookie:\n"
            r"\t\treturn &bpf_get_netns_cookie_sock_ops_proto;\n",
            "net/core/filter.c:wire_sock_ops_cookie",
        )
        changed_filt = True

    if "bpf_get_netns_cookie_sk_msg_proto" not in text:
        anchor = (
            "static const struct bpf_func_proto bpf_get_netns_cookie_sock_ops_proto = {\n"
            "\t.func\t\t= bpf_get_netns_cookie_sock_ops,\n"
            "\t.gpl_only\t= false,\n"
            "\t.ret_type\t= RET_INTEGER,\n"
            "\t.arg1_type\t= ARG_PTR_TO_CTX_OR_NULL,\n"
            "};"
        )
        addition = (
            "\n\nBPF_CALL_1(bpf_get_netns_cookie_sk_msg, struct sk_msg *, ctx)\n"
            "{\n"
            "\treturn __bpf_get_netns_cookie(ctx ? ctx->sk : NULL);\n"
            "}\n\n"
            "static const struct bpf_func_proto bpf_get_netns_cookie_sk_msg_proto = {\n"
            "\t.func\t\t= bpf_get_netns_cookie_sk_msg,\n"
            "\t.gpl_only\t= false,\n"
            "\t.ret_type\t= RET_INTEGER,\n"
            "\t.arg1_type\t= ARG_PTR_TO_CTX_OR_NULL,\n"
            "};"
        )
        text = replace_once(
            text, anchor, anchor + addition, "net/core/filter.c:define_sk_msg_cookie"
        )
        text = replace_regex_once(
            text,
            r"(sk_msg_func_proto\(enum bpf_func_id func_id, const struct bpf_prog \*prog\)"
            r"[\s\S]*?case BPF_FUNC_sk_storage_delete:\n"
            r"\t\treturn &bpf_sk_storage_delete_proto;\n)",
            r"\1\tcase BPF_FUNC_get_netns_cookie:\n"
            r"\t\treturn &bpf_get_netns_cookie_sk_msg_proto;\n",
            "net/core/filter.c:wire_sk_msg_cookie",
        )
        changed_filt = True

    if changed_filt:
        write_text(filt, text)
        print("[a17-5.10] net/core/filter.c: 已添加 BPF_FUNC_get_netns_cookie (SOCK_OPS + SK_MSG)")
    else:
        print("[a17-5.10] net/core/filter.c: netns_cookie helpers 已存在，跳过")

    # 3b. kernel/bpf/cgroup.c: BPF_PROG_TYPE_CGROUP_SOCKOPT
    cg = root / "kernel/bpf/cgroup.c"
    text = read_text(cg)
    if "bpf_get_netns_cookie_sockopt_proto" not in text:
        anchor = (
            "static const struct bpf_func_proto *\n"
            "cg_sockopt_func_proto(enum bpf_func_id func_id, const struct bpf_prog *prog)\n"
            "{\n"
            "\tswitch (func_id) {\n"
            "#ifdef CONFIG_NET\n"
            "\tcase BPF_FUNC_sk_storage_get:"
        )
        replacement = (
            "#ifdef CONFIG_NET\n"
            "extern u64 __bpf_get_netns_cookie(struct sock *sk);\n\n"
            "BPF_CALL_1(bpf_get_netns_cookie_sockopt, struct bpf_sockopt_kern *, ctx)\n"
            "{\n"
            "\treturn __bpf_get_netns_cookie(ctx ? ctx->sk : NULL);\n"
            "}\n\n"
            "static const struct bpf_func_proto bpf_get_netns_cookie_sockopt_proto = {\n"
            "\t.func\t\t= bpf_get_netns_cookie_sockopt,\n"
            "\t.gpl_only\t= false,\n"
            "\t.ret_type\t= RET_INTEGER,\n"
            "\t.arg1_type\t= ARG_PTR_TO_CTX_OR_NULL,\n"
            "};\n"
            "#endif\n\n"
            "static const struct bpf_func_proto *\n"
            "cg_sockopt_func_proto(enum bpf_func_id func_id, const struct bpf_prog *prog)\n"
            "{\n"
            "\tswitch (func_id) {\n"
            "#ifdef CONFIG_NET\n"
            "\tcase BPF_FUNC_get_netns_cookie:\n"
            "\t\treturn &bpf_get_netns_cookie_sockopt_proto;\n"
            "\tcase BPF_FUNC_sk_storage_get:"
        )
        text = replace_once(text, anchor, replacement, "kernel/bpf/cgroup.c:cg_sockopt")
        write_text(cg, text)
        print("[a17-5.10] kernel/bpf/cgroup.c: 已添加 BPF_FUNC_get_netns_cookie (CGROUP_SOCKOPT)")
    else:
        print("[a17-5.10] kernel/bpf/cgroup.c: bpf_get_netns_cookie_sockopt 已存在，跳过")

    # 3c. SO_NETNS_COOKIE (AOSP #2503056, for <= 5.10.160)
    sockh = root / "include/uapi/asm-generic/socket.h"
    text = read_text(sockh)
    if "SO_NETNS_COOKIE" not in text:
        text = replace_once(
            text,
            "#define SO_DETACH_REUSEPORT_BPF 68\n",
            "#define SO_DETACH_REUSEPORT_BPF 68\n\n#define SO_NETNS_COOKIE\t\t71\n",
            "uapi/asm-generic/socket.h:SO_NETNS_COOKIE",
        )
        write_text(sockh, text)
        print("[a17-5.10] include/uapi/asm-generic/socket.h: 已添加 SO_NETNS_COOKIE (71)")
    else:
        print("[a17-5.10] include/uapi/asm-generic/socket.h: SO_NETNS_COOKIE 已存在，跳过")

    sockc = root / "net/core/sock.c"
    text = read_text(sockc)
    if "case SO_NETNS_COOKIE:" not in text:
        if "extern u64 __bpf_get_netns_cookie(struct sock *sk);" not in text:
            text = replace_once(
                text,
                "EXPORT_SYMBOL(sock_setsockopt);\n",
                "EXPORT_SYMBOL(sock_setsockopt);\n\n"
                "extern u64 __bpf_get_netns_cookie(struct sock *sk);\n",
                "net/core/sock.c:declare_netns_cookie",
            )
        anchor = (
            "\tcase SO_BINDTOIFINDEX:\n"
            "\t\tv.val = sk->sk_bound_dev_if;\n"
            "\t\tbreak;\n\n"
            "\tdefault:\n"
            "\t\t/* We implement the SO_SNDLOWAT etc to not be settable"
        )
        replacement = (
            "\tcase SO_BINDTOIFINDEX:\n"
            "\t\tv.val = sk->sk_bound_dev_if;\n"
            "\t\tbreak;\n\n"
            "\tcase SO_NETNS_COOKIE:\n"
            "\t\tlv = sizeof(u64);\n"
            "\t\tif (len != lv)\n"
            "\t\t\treturn -EINVAL;\n"
            "\t\tv.val64 = __bpf_get_netns_cookie(sk);\n"
            "\t\tbreak;\n\n"
            "\tdefault:\n"
            "\t\t/* We implement the SO_SNDLOWAT etc to not be settable"
        )
        text = replace_once(text, anchor, replacement, "net/core/sock.c:SO_NETNS_COOKIE")
        write_text(sockc, text)
        print("[a17-5.10] net/core/sock.c: 已回移 SO_NETNS_COOKIE getsockopt")
    else:
        print("[a17-5.10] net/core/sock.c: SO_NETNS_COOKIE 已存在，跳过")


# ---------------------------------------------------------------------------
# 3d. BPF_CGROUP_INET{4,6}_BIND return [0, 3] + CAP_NET_BIND_SERVICE bypass
#     (upstream 4ac06a1e013c, KMI-safe: keeps __cgroup_bpf_run_filter_sock_addr
#      EXPORT_SYMBOL 4-arg signature intact)
# ---------------------------------------------------------------------------

def patch_bpf_bind_unpriv_port(root: Path) -> None:
    # 1. include/linux/bpf.h: BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE + BPF_PROG_RUN_ARRAY_FLAGS
    bpfh = root / "include/linux/bpf.h"
    text = read_text(bpfh)
    if "BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE" not in text:
        anchor = "#define __BPF_PROG_RUN_ARRAY(array, ctx, func, check_non_null, set_cg_storage) \\"
        addition = (
            "/* BPF program asks to bypass CAP_NET_BIND_SERVICE in bind. */\n"
            "#define BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE\t\t\t(1 << 0)\n"
            "\n"
            "#define BPF_PROG_RUN_ARRAY_FLAGS(array, ctx, func, ret_flags)\t\t\\\n"
            "\t({\t\t\t\t\t\t\t\t\\\n"
            "\t\tstruct bpf_prog_array_item *_item;\t\t\t\\\n"
            "\t\tstruct bpf_prog *_prog;\t\t\t\t\t\\\n"
            "\t\tstruct bpf_prog_array *_array;\t\t\t\t\\\n"
            "\t\tu32 _ret = 1;\t\t\t\t\t\t\\\n"
            "\t\tu32 func_ret;\t\t\t\t\t\t\\\n"
            "\t\tmigrate_disable();\t\t\t\t\t\\\n"
            "\t\trcu_read_lock();\t\t\t\t\t\\\n"
            "\t\t_array = rcu_dereference(array);\t\t\t\\\n"
            "\t\t_item = &_array->items[0];\t\t\t\t\\\n"
            "\t\twhile ((_prog = READ_ONCE(_item->prog))) {\t\t\\\n"
            "\t\t\tif (unlikely(bpf_cgroup_storage_set(_item->cgroup_storage)))\t\\\n"
            "\t\t\t\tbreak;\t\t\t\t\t\\\n"
            "\t\t\tfunc_ret = func(_prog, ctx);\t\t\t\\\n"
            "\t\t\t_ret &= (func_ret & 1);\t\t\t\t\\\n"
            "\t\t\t*(ret_flags) |= (func_ret >> 1);\t\t\\\n"
            "\t\t\tbpf_cgroup_storage_unset();\t\t\t\\\n"
            "\t\t\t_item++;\t\t\t\t\t\\\n"
            "\t\t}\t\t\t\t\t\t\t\\\n"
            "\t\trcu_read_unlock();\t\t\t\t\t\\\n"
            "\t\tmigrate_enable();\t\t\t\t\t\\\n"
            "\t\t_ret;\t\t\t\t\t\t\t\\\n"
            "\t })\n\n"
        )
        text = replace_once(text, anchor, addition + anchor, "include/linux/bpf.h:BPF_PROG_RUN_ARRAY_FLAGS")
        write_text(bpfh, text)
        print("[a17-5.10] include/linux/bpf.h: 已添加 BPF_PROG_RUN_ARRAY_FLAGS 与 BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE")
    else:
        print("[a17-5.10] include/linux/bpf.h: BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE 已存在，跳过")

    # 2. include/net/inet_common.h: BIND_NO_CAP_NET_BIND_SERVICE
    ineth = root / "include/net/inet_common.h"
    text = read_text(ineth)
    if "BIND_NO_CAP_NET_BIND_SERVICE" not in text:
        anchor = "/* Called from BPF program. */\n#define BIND_FROM_BPF\t\t\t(1 << 2)\n"
        replacement = (
            anchor
            + "/* Skip CAP_NET_BIND_SERVICE check. */\n"
            + "#define BIND_NO_CAP_NET_BIND_SERVICE\t(1 << 3)\n"
        )
        text = replace_once(text, anchor, replacement, "include/net/inet_common.h:BIND_NO_CAP_NET_BIND_SERVICE")
        write_text(ineth, text)
        print("[a17-5.10] include/net/inet_common.h: 已添加 BIND_NO_CAP_NET_BIND_SERVICE")
    else:
        print("[a17-5.10] include/net/inet_common.h: BIND_NO_CAP_NET_BIND_SERVICE 已存在，跳过")

    # 3. include/linux/bpf-cgroup.h: KMI-safe __cgroup_bpf_run_filter_sock_addr_flags + BPF_CGROUP_RUN_PROG_INET_BIND
    bcgh = root / "include/linux/bpf-cgroup.h"
    text = read_text(bcgh)
    if "BPF_CGROUP_RUN_PROG_INET_BIND(" not in text:
        decl_anchor = (
            "int __cgroup_bpf_run_filter_sock_addr(struct sock *sk,\n"
            "\t\t\t\t      struct sockaddr *uaddr,\n"
            "\t\t\t\t      enum bpf_attach_type type,\n"
            "\t\t\t\t      void *t_ctx);"
        )
        decl_repl = (
            decl_anchor
            + "\n\nint __cgroup_bpf_run_filter_sock_addr_flags(struct sock *sk,\n"
            "\t\t\t\t\t    struct sockaddr *uaddr,\n"
            "\t\t\t\t\t    enum bpf_attach_type type,\n"
            "\t\t\t\t\t    void *t_ctx,\n"
            "\t\t\t\t\t    u32 *flags);"
        )
        text = replace_once(text, decl_anchor, decl_repl, "include/linux/bpf-cgroup.h:decl_flags")

        macro_anchor = (
            "#define BPF_CGROUP_RUN_PROG_INET6_BIND(sk, uaddr)\t\t\t       \\\n"
            "\tBPF_CGROUP_RUN_SA_PROG(sk, uaddr, BPF_CGROUP_INET6_BIND)"
        )
        macro_repl = (
            macro_anchor
            + "\n\n#define BPF_CGROUP_RUN_PROG_INET_BIND(sk, uaddr, type, bind_flags)\t       \\\n"
            "({\t\t\t\t\t\t\t\t\t       \\\n"
            "\tu32 __flags = 0;\t\t\t\t\t\t       \\\n"
            "\tint __ret = 0;\t\t\t\t\t\t\t       \\\n"
            "\tif (cgroup_bpf_enabled) {\t\t\t\t\t       \\\n"
            "\t\t__ret = __cgroup_bpf_run_filter_sock_addr_flags(sk, uaddr,     \\\n"
            "\t\t\t\t\t\t\t\ttype, NULL,    \\\n"
            "\t\t\t\t\t\t\t\t&__flags);     \\\n"
            "\t\tif (__flags & BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE)\t       \\\n"
            "\t\t\t*(bind_flags) |= BIND_NO_CAP_NET_BIND_SERVICE;\t       \\\n"
            "\t}\t\t\t\t\t\t\t\t       \\\n"
            "\t__ret;\t\t\t\t\t\t\t\t       \\\n"
            "})"
        )
        text = replace_once(text, macro_anchor, macro_repl, "include/linux/bpf-cgroup.h:macro_inet_bind")

        stub_anchor = "#define BPF_CGROUP_RUN_PROG_INET6_BIND(sk, uaddr) ({ 0; })"
        stub_repl = (
            stub_anchor
            + "\n#define BPF_CGROUP_RUN_PROG_INET_BIND(sk, uaddr, type, flags) ({ 0; })"
        )
        text = replace_once(text, stub_anchor, stub_repl, "include/linux/bpf-cgroup.h:stub_inet_bind")
        write_text(bcgh, text)
        print("[a17-5.10] include/linux/bpf-cgroup.h: 已添加 KMI 兼容 BPF_CGROUP_RUN_PROG_INET_BIND")
    else:
        print("[a17-5.10] include/linux/bpf-cgroup.h: BPF_CGROUP_RUN_PROG_INET_BIND 已存在，跳过")

    # 4. kernel/bpf/cgroup.c: __cgroup_bpf_run_filter_sock_addr_flags + keep EXPORT_SYMBOL wrapper
    cg = root / "kernel/bpf/cgroup.c"
    text = read_text(cg)
    if "__cgroup_bpf_run_filter_sock_addr_flags(" not in text:
        old_fn = (
            "int __cgroup_bpf_run_filter_sock_addr(struct sock *sk,\n"
            "\t\t\t\t      struct sockaddr *uaddr,\n"
            "\t\t\t\t      enum bpf_attach_type type,\n"
            "\t\t\t\t      void *t_ctx)\n"
            "{\n"
            "\tstruct bpf_sock_addr_kern ctx = {\n"
            "\t\t.sk = sk,\n"
            "\t\t.uaddr = uaddr,\n"
            "\t\t.t_ctx = t_ctx,\n"
            "\t};\n"
            "\tstruct sockaddr_storage unspec;\n"
            "\tstruct cgroup *cgrp;\n"
            "\tint ret;\n"
            "\n"
            "\t/* Check socket family since not all sockets represent network\n"
            "\t * endpoint (e.g. AF_UNIX).\n"
            "\t */\n"
            "\tif (sk->sk_family != AF_INET && sk->sk_family != AF_INET6)\n"
            "\t\treturn 0;\n"
            "\n"
            "\tif (!ctx.uaddr) {\n"
            "\t\tmemset(&unspec, 0, sizeof(unspec));\n"
            "\t\tctx.uaddr = (struct sockaddr *)&unspec;\n"
            "\t}\n"
            "\n"
            "\tcgrp = sock_cgroup_ptr(&sk->sk_cgrp_data);\n"
            "\tret = BPF_PROG_RUN_ARRAY(cgrp->bpf.effective[type], &ctx, BPF_PROG_RUN);\n"
            "\n"
            "\treturn ret == 1 ? 0 : -EPERM;\n"
            "}\n"
            "EXPORT_SYMBOL(__cgroup_bpf_run_filter_sock_addr);"
        )
        new_fn = (
            "int __cgroup_bpf_run_filter_sock_addr_flags(struct sock *sk,\n"
            "\t\t\t\t\t    struct sockaddr *uaddr,\n"
            "\t\t\t\t\t    enum bpf_attach_type type,\n"
            "\t\t\t\t\t    void *t_ctx,\n"
            "\t\t\t\t\t    u32 *flags)\n"
            "{\n"
            "\tstruct bpf_sock_addr_kern ctx = {\n"
            "\t\t.sk = sk,\n"
            "\t\t.uaddr = uaddr,\n"
            "\t\t.t_ctx = t_ctx,\n"
            "\t};\n"
            "\tstruct sockaddr_storage unspec;\n"
            "\tstruct cgroup *cgrp;\n"
            "\tint ret;\n"
            "\n"
            "\t/* Check socket family since not all sockets represent network\n"
            "\t * endpoint (e.g. AF_UNIX).\n"
            "\t */\n"
            "\tif (sk->sk_family != AF_INET && sk->sk_family != AF_INET6)\n"
            "\t\treturn 0;\n"
            "\n"
            "\tif (!ctx.uaddr) {\n"
            "\t\tmemset(&unspec, 0, sizeof(unspec));\n"
            "\t\tctx.uaddr = (struct sockaddr *)&unspec;\n"
            "\t}\n"
            "\n"
            "\tcgrp = sock_cgroup_ptr(&sk->sk_cgrp_data);\n"
            "\tret = BPF_PROG_RUN_ARRAY_FLAGS(cgrp->bpf.effective[type], &ctx,\n"
            "\t\t\t\t       BPF_PROG_RUN, flags);\n"
            "\n"
            "\treturn ret == 1 ? 0 : -EPERM;\n"
            "}\n"
            "\n"
            "int __cgroup_bpf_run_filter_sock_addr(struct sock *sk,\n"
            "\t\t\t\t      struct sockaddr *uaddr,\n"
            "\t\t\t\t      enum bpf_attach_type type,\n"
            "\t\t\t\t      void *t_ctx)\n"
            "{\n"
            "\tu32 unused_flags = 0;\n"
            "\n"
            "\treturn __cgroup_bpf_run_filter_sock_addr_flags(sk, uaddr, type, t_ctx,\n"
            "\t\t\t\t\t\t       &unused_flags);\n"
            "}\n"
            "EXPORT_SYMBOL(__cgroup_bpf_run_filter_sock_addr);"
        )
        text = replace_once(text, old_fn, new_fn, "kernel/bpf/cgroup.c:sock_addr_flags")
        write_text(cg, text)
        print("[a17-5.10] kernel/bpf/cgroup.c: 已实现 __cgroup_bpf_run_filter_sock_addr_flags（保留原 EXPORT_SYMBOL 签名）")
    else:
        print("[a17-5.10] kernel/bpf/cgroup.c: __cgroup_bpf_run_filter_sock_addr_flags 已存在，跳过")

    # 5. kernel/bpf/verifier.c: allow BPF_CGROUP_INET{4,6}_BIND return range [0, 3]
    vf = root / "kernel/bpf/verifier.c"
    text = read_text(vf)
    if "env->prog->expected_attach_type == BPF_CGROUP_INET4_BIND" not in text:
        anchor = (
            "\t\t    env->prog->expected_attach_type == BPF_CGROUP_INET4_GETSOCKNAME ||\n"
            "\t\t    env->prog->expected_attach_type == BPF_CGROUP_INET6_GETSOCKNAME)\n"
            "\t\t\trange = tnum_range(1, 1);\n"
            "\t\tbreak;"
        )
        replacement = (
            "\t\t    env->prog->expected_attach_type == BPF_CGROUP_INET4_GETSOCKNAME ||\n"
            "\t\t    env->prog->expected_attach_type == BPF_CGROUP_INET6_GETSOCKNAME)\n"
            "\t\t\trange = tnum_range(1, 1);\n"
            "\t\tif (env->prog->expected_attach_type == BPF_CGROUP_INET4_BIND ||\n"
            "\t\t    env->prog->expected_attach_type == BPF_CGROUP_INET6_BIND)\n"
            "\t\t\trange = tnum_range(0, 3);\n"
            "\t\tbreak;"
        )
        text = replace_once(text, anchor, replacement, "kernel/bpf/verifier.c:check_return_code_bind")
        write_text(vf, text)
        print("[a17-5.10] kernel/bpf/verifier.c: 已放行 BPF_CGROUP_INET{4,6}_BIND 返回值 [0, 3]")
    else:
        print("[a17-5.10] kernel/bpf/verifier.c: BPF_CGROUP_INET{4,6}_BIND [0, 3] 已存在，跳过")

    # 6. net/ipv4/af_inet.c: pass &flags through BPF_CGROUP_RUN_PROG_INET_BIND & honor BIND_NO_CAP_NET_BIND_SERVICE
    af4 = root / "net/ipv4/af_inet.c"
    text = read_text(af4)
    if "BIND_NO_CAP_NET_BIND_SERVICE" not in text:
        text = replace_once(
            text,
            "int inet_bind(struct socket *sock, struct sockaddr *uaddr, int addr_len)\n"
            "{\n"
            "\tstruct sock *sk = sock->sk;\n",
            "int inet_bind(struct socket *sock, struct sockaddr *uaddr, int addr_len)\n"
            "{\n"
            "\tstruct sock *sk = sock->sk;\n"
            "\tu32 flags = BIND_WITH_LOCK;\n",
            "net/ipv4/af_inet.c:inet_bind_flags",
        )
        text = replace_once(
            text,
            "\terr = BPF_CGROUP_RUN_PROG_INET4_BIND(sk, uaddr);\n"
            "\tif (err)\n"
            "\t\treturn err;\n"
            "\n"
            "\treturn __inet_bind(sk, uaddr, addr_len, BIND_WITH_LOCK);",
            "\terr = BPF_CGROUP_RUN_PROG_INET_BIND(sk, uaddr,\n"
            "\t\t\t\t\t    BPF_CGROUP_INET4_BIND, &flags);\n"
            "\tif (err)\n"
            "\t\treturn err;\n"
            "\n"
            "\treturn __inet_bind(sk, uaddr, addr_len, flags);",
            "net/ipv4/af_inet.c:inet_bind_call",
        )
        text = replace_once(
            text,
            "\terr = -EACCES;\n"
            "\tif (snum && inet_port_requires_bind_service(net, snum) &&\n"
            "\t    !ns_capable(net->user_ns, CAP_NET_BIND_SERVICE))\n"
            "\t\tgoto out;",
            "\terr = -EACCES;\n"
            "\tif (!(flags & BIND_NO_CAP_NET_BIND_SERVICE) &&\n"
            "\t    snum && inet_port_requires_bind_service(net, snum) &&\n"
            "\t    !ns_capable(net->user_ns, CAP_NET_BIND_SERVICE))\n"
            "\t\tgoto out;",
            "net/ipv4/af_inet.c:cap_net_bind",
        )
        write_text(af4, text)
        print("[a17-5.10] net/ipv4/af_inet.c: 已支持 BIND_NO_CAP_NET_BIND_SERVICE")
    else:
        print("[a17-5.10] net/ipv4/af_inet.c: BIND_NO_CAP_NET_BIND_SERVICE 已存在，跳过")

    # 7. net/ipv6/af_inet6.c: pass &flags through BPF_CGROUP_RUN_PROG_INET_BIND & honor BIND_NO_CAP_NET_BIND_SERVICE
    af6 = root / "net/ipv6/af_inet6.c"
    text = read_text(af6)
    if "BIND_NO_CAP_NET_BIND_SERVICE" not in text:
        text = replace_once(
            text,
            "\tif (snum && inet_port_requires_bind_service(net, snum) &&\n"
            "\t    !ns_capable(net->user_ns, CAP_NET_BIND_SERVICE))\n"
            "\t\treturn -EACCES;",
            "\tif (!(flags & BIND_NO_CAP_NET_BIND_SERVICE) &&\n"
            "\t    snum && inet_port_requires_bind_service(net, snum) &&\n"
            "\t    !ns_capable(net->user_ns, CAP_NET_BIND_SERVICE))\n"
            "\t\treturn -EACCES;",
            "net/ipv6/af_inet6.c:cap_net_bind",
        )
        text = replace_once(
            text,
            "int inet6_bind(struct socket *sock, struct sockaddr *uaddr, int addr_len)\n"
            "{\n"
            "\tstruct sock *sk = sock->sk;\n",
            "int inet6_bind(struct socket *sock, struct sockaddr *uaddr, int addr_len)\n"
            "{\n"
            "\tstruct sock *sk = sock->sk;\n"
            "\tu32 flags = BIND_WITH_LOCK;\n",
            "net/ipv6/af_inet6.c:inet6_bind_flags",
        )
        text = replace_once(
            text,
            "\terr = BPF_CGROUP_RUN_PROG_INET6_BIND(sk, uaddr);\n"
            "\tif (err)\n"
            "\t\treturn err;\n"
            "\n"
            "\treturn __inet6_bind(sk, uaddr, addr_len, BIND_WITH_LOCK);",
            "\terr = BPF_CGROUP_RUN_PROG_INET_BIND(sk, uaddr,\n"
            "\t\t\t\t\t    BPF_CGROUP_INET6_BIND, &flags);\n"
            "\tif (err)\n"
            "\t\treturn err;\n"
            "\n"
            "\treturn __inet6_bind(sk, uaddr, addr_len, flags);",
            "net/ipv6/af_inet6.c:inet6_bind_call",
        )
        write_text(af6, text)
        print("[a17-5.10] net/ipv6/af_inet6.c: 已支持 BIND_NO_CAP_NET_BIND_SERVICE")
    else:
        print("[a17-5.10] net/ipv6/af_inet6.c: BIND_NO_CAP_NET_BIND_SERVICE 已存在，跳过")


# ---------------------------------------------------------------------------
# 4. Tracing: Make trace_marker{,_raw} stream-like (AOSP #4515052)
# ---------------------------------------------------------------------------

def patch_trace_marker(root: Path) -> None:
    path = root / "kernel/trace/trace.c"
    text = read_text(path)
    if "tracing_mark_open" in text:
        print("[a17-5.10] kernel/trace/trace.c: trace_marker stream-like 已存在，跳过")
        return

    # 4a. Drop *fpos += written in tracing_mark_write
    old_mw = (
        "\tif (tt)\n"
        "\t\tevent_triggers_post_call(tr->trace_marker_file, tt);\n\n"
        "\tif (written > 0)\n"
        "\t\t*fpos += written;\n\n"
        "\treturn written;"
    )
    new_mw = (
        "\tif (tt)\n"
        "\t\tevent_triggers_post_call(tr->trace_marker_file, tt);\n\n"
        "\treturn written;"
    )
    text = replace_once(text, old_mw, new_mw, "trace.c:tracing_mark_write_fpos")

    # 4b. Drop *fpos += written in tracing_mark_raw_write
    old_mrw = (
        "\t__buffer_unlock_commit(buffer, event);\n\n"
        "\tif (written > 0)\n"
        "\t\t*fpos += written;\n\n"
        "\treturn written;"
    )
    new_mrw = (
        "\t__buffer_unlock_commit(buffer, event);\n\n"
        "\treturn written;"
    )
    text = replace_once(text, old_mrw, new_mrw, "trace.c:tracing_mark_raw_write_fpos")

    # 4c. Add tracing_mark_open and update tracing_mark{,_raw}_fops
    # 放在 tracing_mark_fops 紧上方（tracing_open_generic_tr 已在前文定义），
    # 兼容 5.10.43~5.10.168 尚无 tracing_release_file_tr 的早期树。
    old_fops = (
        "static const struct file_operations tracing_mark_fops = {\n"
        "\t.open\t\t= tracing_open_generic_tr,\n"
        "\t.write\t\t= tracing_mark_write,\n"
        "\t.llseek\t\t= generic_file_llseek,\n"
        "\t.release\t= tracing_release_generic_tr,\n"
        "};\n\n"
        "static const struct file_operations tracing_mark_raw_fops = {\n"
        "\t.open\t\t= tracing_open_generic_tr,\n"
        "\t.write\t\t= tracing_mark_raw_write,\n"
        "\t.llseek\t\t= generic_file_llseek,\n"
        "\t.release\t= tracing_release_generic_tr,\n"
        "};"
    )
    new_fops = (
        "static int tracing_mark_open(struct inode *inode, struct file *filp)\n"
        "{\n"
        "\tstream_open(inode, filp);\n"
        "\treturn tracing_open_generic_tr(inode, filp);\n"
        "}\n\n"
        "static const struct file_operations tracing_mark_fops = {\n"
        "\t.open\t\t= tracing_mark_open,\n"
        "\t.write\t\t= tracing_mark_write,\n"
        "\t.release\t= tracing_release_generic_tr,\n"
        "};\n\n"
        "static const struct file_operations tracing_mark_raw_fops = {\n"
        "\t.open\t\t= tracing_mark_open,\n"
        "\t.write\t\t= tracing_mark_raw_write,\n"
        "\t.release\t= tracing_release_generic_tr,\n"
        "};"
    )
    text = replace_once(text, old_fops, new_fops, "trace.c:tracing_mark_fops")
    write_text(path, text)
    print("[a17-5.10] kernel/trace/trace.c: 已回移 trace_marker{,_raw} stream_open() (AOSP #4515052)")


# ---------------------------------------------------------------------------
# 5. SELinux AOSP android12-5.10 backports
# ---------------------------------------------------------------------------

def patch_selinux(root: Path) -> None:
    # 5a. security/selinux/ss/services.c: ignore unknown extended permissions (AOSP #3451971)
    svc = root / "security/selinux/ss/services.c"
    text = read_text(svc)
    if "unknown extended permission" not in text:
        p = text.find("void services_compute_xperms_decision(")
        if p < 0:
            raise PatchError("[selinux/ss/services.c] 未找到 services_compute_xperms_decision")
        q = text.find("\n}\n", p)
        if q < 0:
            raise PatchError("[selinux/ss/services.c] 未找到 services_compute_xperms_decision 结束符")
        body = text[p:q]
        old1 = (
            "\t} else {\n"
            "\t\tBUG();\n"
            "\t}\n\n"
            "\tif (node->key.specified == AVTAB_XPERMS_ALLOWED) {"
        )
        new1 = (
            "\t} else {\n"
            "\t\tpr_warn_once(\n"
            "\t\t\t\"SELinux: unknown extended permission (%u) will be ignored\\n\",\n"
            "\t\t\tnode->datum.u.xperms->specified);\n"
            "\t\treturn;\n"
            "\t}\n\n"
            "\tif (node->key.specified == AVTAB_XPERMS_ALLOWED) {"
        )
        body = replace_once(body, old1, new1, "services.c:xperms_bug1")

        old2 = "\t} else {\n\t\tBUG();\n\t}"
        new2 = (
            "\t} else {\n"
            "\t\tpr_warn_once(\"SELinux: unknown specified key (%u)\\n\",\n"
            "\t\t\t     node->key.specified);\n"
            "\t}"
        )
        body = replace_once(body, old2, new2, "services.c:xperms_bug2")
        text = text[:p] + body + text[q:]
        write_text(svc, text)
        print("[a17-5.10] security/selinux/ss/services.c: 已回移忽略未知 xperms (AOSP #3451971)")
    else:
        print("[a17-5.10] security/selinux/ss/services.c: unknown xperms 修复已存在，跳过")

    # 5b & 5c. security/selinux/hooks.c: functionfs (AOSP #3770051) + securityfs (AOSP #4230058)
    hooks = root / "security/selinux/hooks.c"
    text = read_text(hooks)
    changed_hooks = False

    # functionfs in selinux_is_genfs_special_handling
    fn_start = text.find("selinux_is_genfs_special_handling(")
    if fn_start < 0:
        raise PatchError("[selinux/hooks.c] 未找到 selinux_is_genfs_special_handling")
    fn_end = text.find("\n}\n", fn_start)
    if fn_end < 0:
        raise PatchError("[selinux/hooks.c] 未找到 selinux_is_genfs_special_handling 结束符")
    fn_body = text[fn_start:fn_end]
    if '"functionfs"' not in fn_body:
        old_tail = '!strcmp(sb->s_type->name, "cgroup2")));'
        new_tail = (
            '!strcmp(sb->s_type->name, "cgroup2"))) ||\n'
            '\t\t!strcmp(sb->s_type->name, "functionfs");'
        )
        fn_body = replace_once(
            fn_body, old_tail, new_tail, "hooks.c:genfs_special_functionfs"
        )
        text = text[:fn_start] + fn_body + text[fn_end:]
        changed_hooks = True
        print("[a17-5.10] security/selinux/hooks.c: 已添加 functionfs genfs special handling")
    else:
        print("[a17-5.10] security/selinux/hooks.c: functionfs special handling 已存在，跳过")

    # securityfs & functionfs in SE_SBGENFS block of selinux_set_mnt_opts
    m = re.search(
        r'(if \(!strcmp\(sb->s_type->name, "debugfs"\) \|\|[\s\S]*?)(\)\n\t\tsbsec->flags \|= SE_SBGENFS;)',
        text,
    )
    if not m:
        raise PatchError("[selinux/hooks.c] 未找到 selinux_set_mnt_opts SE_SBGENFS 块")
    cond = m.group(1)
    added = []
    if '"securityfs"' not in cond:
        cond += ' ||\n\t    !strcmp(sb->s_type->name, "securityfs")'
        added.append("securityfs")
    if '"functionfs"' not in cond:
        cond += ' ||\n\t    !strcmp(sb->s_type->name, "functionfs")'
        added.append("functionfs")
    if added:
        text = text[: m.start(1)] + cond + text[m.end(1) :]
        changed_hooks = True
        print(f"[a17-5.10] security/selinux/hooks.c: SE_SBGENFS 已添加 {', '.join(added)}")
    else:
        print("[a17-5.10] security/selinux/hooks.c: SE_SBGENFS 已包含 securityfs/functionfs，跳过")

    if changed_hooks:
        write_text(hooks, text)


# ---------------------------------------------------------------------------
# Post-apply invariant verification
# ---------------------------------------------------------------------------

def verify_all(root: Path) -> None:
    checks = [
        ("fs/eventpoll.c", "SYSCALL_DEFINE6(epoll_pwait2"),
        ("fs/eventpoll.c", "COMPAT_SYSCALL_DEFINE6(epoll_pwait2"),
        ("fs/eventpoll.c", "ep_timeout_to_timespec"),
        ("include/uapi/asm-generic/unistd.h", "#define __NR_epoll_pwait2 441"),
        ("include/uapi/asm-generic/unistd.h", "compat_sys_epoll_pwait2"),
        ("arch/arm64/include/asm/unistd32.h", "__SYSCALL(__NR_epoll_pwait2, compat_sys_epoll_pwait2)"),
        ("include/linux/syscalls.h", "sys_epoll_pwait2("),
        ("include/linux/compat.h", "compat_sys_epoll_pwait2("),
        ("kernel/sys_ni.c", "COND_SYSCALL_COMPAT(epoll_pwait2);"),
        ("kernel/sys.c", UNAME_SPOOF_MARKER),
        ("kernel/sys.c", '"5.15.205"'),
        ("net/core/filter.c", "u64 __bpf_get_netns_cookie(struct sock *sk);\n"),
        ("net/core/filter.c", "bpf_get_netns_cookie_sock_ops_proto"),
        ("net/core/filter.c", "bpf_get_netns_cookie_sk_msg_proto"),
        ("kernel/bpf/cgroup.c", "bpf_get_netns_cookie_sockopt_proto"),
        ("include/uapi/asm-generic/socket.h", "SO_NETNS_COOKIE"),
        ("net/core/sock.c", "case SO_NETNS_COOKIE:"),
        ("include/linux/bpf.h", "BPF_RET_BIND_NO_CAP_NET_BIND_SERVICE"),
        ("include/linux/bpf.h", "BPF_PROG_RUN_ARRAY_FLAGS("),
        ("include/net/inet_common.h", "BIND_NO_CAP_NET_BIND_SERVICE"),
        ("include/linux/bpf-cgroup.h", "BPF_CGROUP_RUN_PROG_INET_BIND("),
        ("kernel/bpf/cgroup.c", "__cgroup_bpf_run_filter_sock_addr_flags("),
        ("kernel/bpf/verifier.c", "env->prog->expected_attach_type == BPF_CGROUP_INET4_BIND"),
        ("net/ipv4/af_inet.c", "BIND_NO_CAP_NET_BIND_SERVICE"),
        ("net/ipv6/af_inet6.c", "BIND_NO_CAP_NET_BIND_SERVICE"),
        ("kernel/trace/trace.c", "tracing_mark_open"),
        ("security/selinux/ss/services.c", "unknown extended permission"),
        ("security/selinux/hooks.c", '"securityfs"'),
        ("security/selinux/hooks.c", '"functionfs"'),
    ]
    for rel, needle in checks:
        content = read_text(root / rel)
        if needle not in content:
            raise PatchError(f"[校验失败] {rel} 缺少预期片段: {needle!r}")

    # Verify syscall counts >= 442
    for rel, macro in [
        ("include/uapi/asm-generic/unistd.h", "__NR_syscalls"),
        ("arch/arm64/include/asm/unistd.h", "__NR_compat_syscalls"),
    ]:
        m = re.search(rf"^#define\s+{macro}\s+(\d+)\b", read_text(root / rel), re.MULTILINE)
        if not m or int(m.group(1)) < 442:
            raise PatchError(f"[校验失败] {rel} 中 {macro} 小于 442")

    # Verify trace_marker no longer uses generic_file_llseek
    tr = read_text(root / "kernel/trace/trace.c")
    for fops_name in ("tracing_mark_fops", "tracing_mark_raw_fops"):
        idx = tr.find(f"static const struct file_operations {fops_name} = {{")
        end = tr.find("};", idx)
        if idx < 0 or end < 0 or "generic_file_llseek" in tr[idx:end]:
            raise PatchError(f"[校验失败] kernel/trace/trace.c 中 {fops_name} 未移除 generic_file_llseek")


def main() -> int:
    if len(sys.argv) != 2:
        print("用法: python3 apply.py <kernel-common-dir>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    if not (root / "Makefile").is_file():
        print(f"::error::目标目录不是内核源码根目录: {root}", file=sys.stderr)
        return 1

    print(f"=== 开始应用 android12-5.10 Android 17 兼容补丁 ({root}) ===")
    patch_eventpoll_c(root)
    patch_epoll_pwait2_wiring(root)
    patch_sys_newuname(root)
    patch_bpf_netns_cookie(root)
    patch_bpf_bind_unpriv_port(root)
    patch_trace_marker(root)
    patch_selinux(root)
    verify_all(root)
    print("=== android12-5.10 Android 17 兼容补丁全部应用并校验通过 ===")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PatchError as exc:
        print(f"::error::5.10 Android 17 兼容补丁失败: {exc}", file=sys.stderr)
        sys.exit(1)
