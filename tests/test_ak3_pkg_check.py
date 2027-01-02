"""Exercise the packaging checks with the regular and fast build arguments."""

import gzip
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HEADER = bytes(0x38) + b"ARM\x64Linux version 6.6.118\0"
ENABLED = b"CONFIG_KSU_SUSFS=y\n"


class PackageCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = os.environ.copy()
        if os.name == "nt" and not shutil.which("sh"):
            git_bin = Path(shutil.which("git")).parents[1] / "bin"
            self.env["PATH"] = str(git_bin) + os.pathsep + self.env["PATH"]
        self.script = self.root / "anykernel.sh"
        self.script.write_bytes(b". tools/ak3-core.sh\n")
        self.write_image()

    def write_image(self, payload=b""):
        (self.root / "Image").write_bytes((HEADER + payload).ljust(1024 * 1024, b"\0"))

    def check(self, *args, status=0):
        command = [
            sys.executable, "-X", "utf8", ROOT / "scripts/ak3_pkg_check.py",
            "Image", "anykernel.sh", *args,
        ]
        result = subprocess.run(command, cwd=self.root, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, status, result)
        if status:
            self.assertIn("::error::", result.stderr)
            return result.stderr
        self.assertIn("打包前镜像与脚本校验通过", result.stdout)
        return result.stdout

    def test_embedded_config_takes_priority_over_file(self):
        self.write_image(b"IKCFG_ST" + gzip.compress(ENABLED) + b"IKCFG_ED")
        (self.root / ".config").write_bytes(b"CONFIG_KSU_SUSFS=n\n")
        self.assertIn("校验通过 (true)", self.check("--susfs", "true", "--config", ".config"))
        self.assertIn("实际内核配置为 True", self.check("--susfs", "false", status=1))

    def test_missing_config_warns_but_truncated_config_fails(self):
        self.assertIn("::warning::", self.check("--susfs", "false"))
        self.write_image(b"IKCFG_ST" + gzip.compress(ENABLED))
        (self.root / ".config").write_bytes(ENABLED)
        self.assertIn("IKCONFIG 不完整", self.check("--susfs", "true", "--config", ".config", status=1))

    def test_empty_config_is_not_a_missing_config(self):
        (self.root / ".config").write_bytes(b"")
        self.assertIn("校验通过 (false)", self.check("--susfs", "false", "--config", ".config"))

    def test_optional_metadata_checks_reject_unrecognized_values(self):
        self.write_image(b"v2.2.3-ab1234@unrecognized\0")
        self.script.write_bytes(b". tools/ak3-core.sh\nui_print 'other'\n")
        self.check()
        self.assertIn("内核元信息", self.check("--with-ksu", "--check-manifest", status=1))
        self.assertIn("模板摘要", self.check("--check-manifest", status=1))

    def test_regular_and_fast_build_metadata(self):
        # Use the same builder stamp and script finalization as the build jobs.
        template = ROOT / "ak3-template/fastbuild-6.6.sh"
        self.script.write_bytes(template.read_bytes().replace(b"\r\n", b"\n"))
        setup = (ROOT / "scripts/ksu_post_setup.sh").read_bytes().replace(b"\r\n", b"\n")
        (self.root / "setup.sh").write_bytes(setup)
        (self.root / "kernel").mkdir()
        version = self.root / "kernel/Kbuild"
        version.write_bytes(b"v33001-abcdef12@$(KSU_VERSION_BRANCH)\n")
        # Keep the setup script's optional git update-index confined to this fixture.
        setup_env = {**self.env, "GIT_DIR": str(self.root / ".git")}
        bash = shutil.which("bash", path=self.env["PATH"])
        for args in ((".", "finasu"), ("--finalize", "anykernel.sh")):
            subprocess.run([bash, "setup.sh", *args], cwd=self.root, env=setup_env, check=True)
        self.write_image(version.read_bytes())
        self.assertIn("::warning::", self.check("--with-ksu", "--susfs", "true"))
        (self.root / ".config").write_bytes(ENABLED)
        output = self.check("--with-ksu", "--susfs", "true", "--check-manifest", "--config", ".config")
        self.assertIn("校验通过 (true)", output)


if __name__ == "__main__":
    unittest.main()
