"""Run build steps against small local kernel trees, without fetching sources."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class BuildStepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.common = self.root / "common"
        self.config = self.common / "arch/arm64/configs/gki_defconfig"
        self.config.parent.mkdir(parents=True)
        self.config.touch()

    def step(self, script, *, status=0, **env):
        bash = shutil.which("bash")
        if os.name == "nt":
            # Use Git Bash, not the Windows launcher for WSL.
            bash = Path(shutil.which("git")).parents[1] / "bin/bash.exe"
        source = (SCRIPTS / script).read_text(encoding="utf-8")
        result = subprocess.run(
            [bash, "-s"], cwd=self.common, capture_output=True, timeout=30,
            input=("wget() { exit 99; }\n" + source).encode(),
            env={**os.environ, "DEFCONFIG": "arch/arm64/configs/gki_defconfig",
                 "GITHUB_ENV": "../env", "GITHUB_WORKSPACE": "..", **env},
        )
        self.assertEqual(result.returncode, status, result)
        return result.stdout.decode()

    def test_fastbuild_package_names(self):
        self.step("fastbuild/set_package_name.sh", ANDROID_VERSION="android15",
                  KERNEL_VERSION="6.6", SUB_VERSION="144_gki", KSU_TYPENAME="FinaSU",
                  KSUVER="33475", USE_NOMOUNT="true")
        self.step("fastbuild/set_package_name.sh", ANDROID_VERSION="android16",
                  KERNEL_VERSION="6.12", SUB_VERSION="69_gki", KSU_TYPENAME="KernelSU-Next",
                  KSUVER="", USE_NOMOUNT="false")
        self.assertEqual((self.root / "env").read_text().splitlines(), [
            "AK3_NAME=FinaSU-33475-android15-6.6.144NoMount",
            "AK3_NAME=KernelSU-Next_kernel-android16-6.12.69",
        ])

    def test_ntsync_requires_both_source_and_header(self):
        drivers = self.common / "drivers/misc"
        drivers.mkdir(parents=True)
        (drivers / "ntsync.c").touch()
        output = self.step("ntsync_compat/apply.sh", status=1,
                           ANDROID_VERSION="android12", KERNEL_VERSION="5.10")
        self.assertIn("NTSync 源码不完整", output)
        self.assertEqual(self.config.read_bytes(), b"")

    def test_ntsync_already_wired_is_idempotent(self):
        files = {
            "drivers/misc/ntsync.c": "",
            "include/uapi/linux/ntsync.h": "",
            "include/linux/lockdep.h": "#define lockdep_assert(x)\n#define LOCK_STATE_NOT_HELD 0\n",
            "drivers/misc/Kconfig": "config NTSYNC\nendmenu\n",
            "drivers/misc/Makefile": "obj-$(CONFIG_NTSYNC) += ntsync.o\n",
        }
        for name, contents in files.items():
            path = self.common / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents.encode())
        self.config.write_bytes(b"CONFIG_MODULES=y\n# CONFIG_NTSYNC is not set\n")
        for _ in range(2):
            self.step("ntsync_compat/apply.sh", ANDROID_VERSION="android15", KERNEL_VERSION="6.6")
            self.assertEqual(self.config.read_bytes(), b"CONFIG_MODULES=y\nCONFIG_NTSYNC=y\n")

    def test_missing_patches_fail_before_writing_config(self):
        base = dict(ANDROID_VERSION="android14", KERNEL_VERSION="6.1")
        msg = self.step("droidspaces_setup.sh", status=1, DROIDSPACES="678",
                        DROIDSPACES_PATCHES="../patches", **base)
        self.assertIn("fix_sysvipc_kabi_6_7_8.patch", msg)
        msg = self.step("network_setup.sh", status=1, OS_PATCH_LEVEL="lts",
                        KERNEL_PATCHES="../patches", **base)
        self.assertIn("0001-net-tcp-backport-BBRv3-to-android14-6.1.patch", msg)
        self.assertEqual(self.config.read_bytes(), b"")
