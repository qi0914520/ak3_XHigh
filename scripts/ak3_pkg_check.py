#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包前校验内核完整性与 AnyKernel3 模板完整性。"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

_ARM64_MAGIC = b"ARM\x64"
_MIN_IMAGE_BYTES = 1024 * 1024
_IKCONFIG_START = b"IKCFG_ST"
_VER_RE = re.compile(
    rb"v?[0-9A-Za-z][0-9A-Za-z._-]{0,36}-[0-9a-fA-F]{6,12}(?:-dirty)?@([A-Za-z0-9._-]+)(?:\x00|\n)"
)
_ABI_SIG = "7895454086265205b41c3c1eeabeef2ff585ff97e9f0716f0c41e1f4c4fe1121"
_SCRIPT_SIG = "4f854c9e1e315f19e04a07af5248719524ec72253e97f1fe809a8839986318e4"


def fail(msg: str) -> None:
    print(f"::error::{msg}", file=sys.stderr)
    sys.exit(1)


def _read_kernel_config(data: bytes, config: Path | None) -> bytes | None:
    # 优先检查成品中的 IKCONFIG。快速构建也保留了最终 .config。
    start = data.find(_IKCONFIG_START + b"\x1f\x8b")
    if start < 0:
        return config.read_bytes() if config is not None else None

    payload_start = start + len(_IKCONFIG_START)
    end = data.find(b"IKCFG_ED", payload_start)
    if end < 0:
        fail("Image 中的 IKCONFIG 不完整")
    return gzip.decompress(data[payload_start:end])


def check_susfs(data: bytes, expected: str, config: Path | None) -> None:
    payload = _read_kernel_config(data, config)
    if payload is None:
        print("::warning::Image 未嵌入 IKCONFIG，无法复核 SUSFS 配置")
        return
    enabled = b"CONFIG_KSU_SUSFS=y" in payload.splitlines()
    if enabled != (expected == "true"):
        fail(f"SUSFS 开关为 {expected}，实际内核配置为 {enabled}，停止打包")
    print(f"SUSFS 配置校验通过 ({expected})")


def _matches_signature(values: Iterable[bytes], prefix: bytes, expected: str) -> bool:
    return any(hashlib.sha256(prefix + value).hexdigest() == expected for value in values)


def check_image(
    image_path: Path, with_ksu: bool, susfs: str | None = None, config: Path | None = None
) -> None:
    if not image_path.is_file():
        fail(f"未找到内核镜像: {image_path}")
    data = image_path.read_bytes()
    if len(data) < _MIN_IMAGE_BYTES:
        fail(f"内核镜像体积异常 ({len(data)} bytes)")
    if data[0x38:0x3C] != _ARM64_MAGIC:
        fail("内核镜像 ARM64 头魔数校验失败")
    if b"Linux version " not in data:
        fail("内核镜像缺少 Linux version 标识")
    if susfs is not None:
        check_susfs(data, susfs, config)
    if with_ksu:
        builders = (match.group(1) for match in _VER_RE.finditer(data))
        if not _matches_signature(builders, b"k:", _ABI_SIG):
            fail("Image 内核元信息校验未通过，终止 AnyKernel3 打包")


def check_script(script_path: Path, check_manifest: bool) -> None:
    if not script_path.is_file():
        fail(f"未找到刷机脚本: {script_path}")
    text = script_path.read_text(encoding="utf-8", errors="strict")
    if ". tools/ak3-core.sh" not in text:
        fail("anykernel.sh 缺少 ak3-core.sh 引入")
    res = subprocess.run(["sh", "-n", str(script_path)], capture_output=True, text=True)
    if res.returncode != 0:
        fail(f"anykernel.sh 语法检查失败: {res.stderr.strip()}")
    if check_manifest:
        lines = map(str.strip, text.splitlines())
        messages = (line.encode("utf-8") for line in lines if line.startswith("ui_print "))
        if not _matches_signature(messages, b"m:", _SCRIPT_SIG):
            fail("anykernel.sh 模板摘要校验未通过，终止 AnyKernel3 打包")


def main() -> None:
    parser = argparse.ArgumentParser(description="AnyKernel3 打包前完整性校验")
    parser.add_argument("image", type=Path)
    parser.add_argument("script", type=Path)
    parser.add_argument("--with-ksu", action="store_true")
    parser.add_argument("--check-manifest", action="store_true")
    parser.add_argument("--susfs", choices=("true", "false"))
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()

    check_image(args.image, args.with_ksu, args.susfs, args.config)
    check_script(args.script, args.check_manifest)
    print("AnyKernel3 打包前镜像与脚本校验通过")


if __name__ == "__main__":
    main()
