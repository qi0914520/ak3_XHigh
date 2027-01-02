"""Keep dropdowns, matrix entries and LTS labels consistent across updates."""

import tempfile
import unittest
from pathlib import Path

from scripts import update_workflow_choices as choices


MATRIX = """jobs:
  build:
    name: "5.10.${{ matrix.sub_level }}"
    strategy:
      matrix:
        include:
          - sub_level: "237"
            os_patch_level: "2025-06"
            revision: "r8"
          - sub_level: "X"
            os_patch_level: "lts"
            revision: "r3"
    with:
      sub_level: ${{ matrix.sub_level }}
"""


class WorkflowChoicesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "kernel.yml"
        self.path.write_text(MATRIX, encoding="utf-8")

    def test_options_include_each_month_in_date_order(self):
        data = {"entries": [{"kernel": "6.6.30", "date": "2024-08"},
                            {"kernel": "6.6.30", "date": "2024-07"}],
                "lts": "6.6.166"}
        auto = "auto (自动匹配最新安全补丁级别)"
        self.assertEqual(choices.build_options({"lts": None}), [auto])
        self.assertEqual(choices.build_options(data),
                         [auto, "30 (2024-07)", "30 (2024-08)", "lts (6.6.166)"])

    def test_append_only_new_months_before_lts_and_preserve_revisions(self):
        data = {"entries": [
            {"kernel": "5.10.246", "date": "2025-12"},
            {"kernel": "5.10.235", "date": "2025-04"},
            {"kernel": "5.10.238", "date": "2025-06"},
            {"kernel": "5.10.240", "date": "2025-09"},
        ]}
        inserted = """          - sub_level: "240"
            os_patch_level: "2025-09"
            revision: "r1"
          - sub_level: "246"
            os_patch_level: "2025-12"
            revision: "r1"
"""
        marker = '          - sub_level: "X"'
        self.assertEqual(choices.sync_matrix_file(data, self.path),
                         (True, ["240-2025-09", "246-2025-12"], []))
        self.assertEqual(choices.sync_matrix_file(data, self.path), (False, [], []))
        self.assertEqual(self.path.read_text(encoding="utf-8"), MATRIX.replace(marker, inserted + marker))

    def test_display_changes_preserve_lts_branch_and_job_input(self):
        self.assertFalse(choices.sync_lts_display({"lts": None}, self.path))
        for version in ("276", "277"):
            data = {"lts": f"5.10.{version}"}
            self.assertTrue(choices.sync_lts_display(data, self.path))
            self.assertFalse(choices.sync_lts_display(data, self.path))
            text = self.path.read_text(encoding="utf-8")
            self.assertIn('name: "5.10.${{ matrix.display_sub || matrix.sub_level }}"', text)
            self.assertIn('sub_level: "X"', text)
            self.assertIn('sub_level: ${{ matrix.sub_level }}', text)
            self.assertIn("display_sub: ${{ matrix.display_sub || '' }}", text)
            self.assertIn(f'display_sub: "{version}"', text)
            self.assertEqual(text.count("display_sub:"), 2)

    def test_lts_date_without_x_accepts_new_month_but_not_display_update(self):
        text = MATRIX.replace('"X"', '"276"')
        text = "".join(line for line in text.splitlines(True) if "revision:" not in line)
        self.path.write_text(text, encoding="utf-8")
        data = {"entries": [{"kernel": "5.10.240", "date": "2025-09"}], "lts": "5.10.277"}
        self.assertEqual(choices.sync_matrix_file(data, self.path), (True, ["240-2025-09"], []))
        self.assertNotIn("revision:", self.path.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "found 0"):
            choices.sync_lts_display(data, self.path)

    def test_missing_or_ambiguous_matrix_is_not_rewritten(self):
        for text in ("", MATRIX.replace('"X"', '"0"').replace('"lts"', '"2025-09"'),
                     MATRIX.replace('"237"', '"X"')):
            for sync in (choices.sync_matrix_file, choices.sync_lts_display):
                with self.subTest(sync=sync.__name__, text=text):
                    self.path.write_bytes(text.encode())
                    with self.assertRaises(ValueError):
                        sync({"lts": "5.10.276"}, self.path)
                    self.assertEqual(self.path.read_bytes(), text.encode())
