"""Regenerate the sub-level dropdown choices in kernel-custom.yml and
auto-append newly published kernel sub-levels to the per-version build
matrices in kernel-a<android>-<kernel>.yml.

Reads data/<android>/<kernel>.json (kept fresh by update_data.py) and:

1. Rewrites the `options:` list of every sub_level_* input in
   .github/workflows/kernel-custom.yml:

    - "auto (自动匹配最新安全补丁级别)"  (keep first, always)
    - "<sublevel> (<ASB month>)"     (one per monthly entry)
    - "lts (<lts full version>)"     (from the JSON "lts" field)

2. Appends newly published ASB quarters (dates newer than anything
   already listed) to the `matrix.include` list of each
   kernel-aXX-*.yml, right before the trailing X/lts entry. Existing
   entries are never touched or removed.
3. Keeps the trailing X/lts entry's `display_sub` field (and the job
   name lines that render it) in sync with the JSON "lts" value, so
   run/job names show a real sub-level number instead of the X
   placeholder.

Idempotent: exits 0 and writes nothing when everything is already
up-to-date. Exits 1 on structural errors (missing file / section).
"""

import json
import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "kernel-custom.yml"

# sub_level input key suffix -> data file (relative to repo root)
VERSIONS = {
    "5_10": "android12/5.10",
    "5_15": "android13/5.15",
    "6_1": "android14/6.1",
    "6_6": "android15/6.6",
}

# data file (relative to repo root) -> matrix workflow file
MATRIX_FILES = {
    "android12/5.10": "kernel-a12-5-10.yml",
    "android13/5.15": "kernel-a13-5-15.yml",
    "android14/6.1": "kernel-a14-6-1.yml",
    "android15/6.6": "kernel-a15-6-6.yml",
}

ITEM_INDENT = "          - "
FIELD_INDENT = "            "


def _monthly_entries(data: dict, *, after: str | None = None) -> Iterator[tuple[str, str]]:
    """Yield (date, sub-level) in publication order, including repeated versions."""
    for entry in sorted(data.get("entries", []), key=lambda entry: entry["date"]):
        date = entry["date"]
        if after is None or date > after:
            yield date, entry["kernel"].rsplit(".", 1)[-1]


def build_options(data: dict) -> list[str]:
    """Build the option labels (without the list dash/indent)."""
    lines = ["auto (自动匹配最新安全补丁级别)"]
    lines.extend(f"{sub} ({date})" for date, sub in _monthly_entries(data))
    lts = data.get("lts")
    if lts:
        lines.append(f"lts ({lts})")
    return lines


def _matrix_items(lines: list[str], name: str, *, require_x: bool) -> tuple[list[str], slice]:
    """Read matrix.include and locate its LTS entry without reformatting YAML.

    Appending months accepts either the X placeholder or an "lts" label.
    A display substitution is only valid for the X placeholder itself.
    """
    for i, line in enumerate(lines):
        if i and line.strip() == "include:" and lines[i - 1].strip() == "matrix:":
            start = i + 1
            break
    else:
        raise ValueError(f"matrix.include block not found in {name}")

    items: list[list[str]] = []
    for line in lines[start:]:
        if line.startswith(ITEM_INDENT):
            items.append([line])
        elif line.startswith(FIELD_INDENT) and line.strip() and not line.lstrip().startswith("- "):
            items[-1].append(line)
        else:
            break

    rows = []
    matches = []
    for item in items:
        row = "".join(item)
        rows.append(row)
        if 'sub_level: "X"' in row or (not require_x and '"lts"' in row):
            matches.append(slice(start, start + len(item)))
        start += len(item)
    if len(matches) != 1:
        raise ValueError(f"expected exactly one X/lts entry in {name}, found {len(matches)}")
    return rows, matches[0]


def _matrix_field(row: str, field: str) -> str:
    match = re.search(rf'{field}: "([^"]+)"', row)
    return match.group(1) if match else ""


def sync_matrix_file(data: dict, wf_path: Path) -> tuple[bool, list[str], list[str]]:
    """Append newer months before LTS. Return (changed, added, removed)."""
    lines = wf_path.read_text(encoding="utf-8").splitlines(keepends=True)
    rows, lts = _matrix_items(lines, wf_path.name, require_x=False)
    dates = {_matrix_field(row, "os_patch_level") for row in rows}
    max_date = max(dates - {"lts"}, default="")
    has_revision = any("revision:" in row for row in rows)

    new_items = []
    for date, sub in _monthly_entries(data, after=max_date):
        row = (f'{ITEM_INDENT}sub_level: "{sub}"\n'
               f'{FIELD_INDENT}os_patch_level: "{date}"\n')
        if has_revision:
            row += f'{FIELD_INDENT}revision: "r1"\n'
        new_items.append(row)

    if not new_items:
        return False, [], []

    # insert the new items right before the X/lts entry
    lines[lts.start:lts.start] = new_items
    wf_path.write_text("".join(lines), encoding="utf-8", newline="")

    added = [
        f"{_matrix_field(row, 'sub_level') or '?'}-{_matrix_field(row, 'os_patch_level') or '?'}"
        for row in new_items
    ]
    return True, added, []


def sync_lts_display(data: dict, wf_path: Path) -> bool:
    """Keep the X/lts matrix entry's display_sub field and the job name
    lines in sync with data["lts"], so run/job names show a real
    sub-level number instead of the X placeholder. The functional
    sub_level: "X" value is preserved (it still selects the -lts branch).

    Idempotent; returns True when the file was modified.
    """
    lts = data.get("lts") or ""
    m = re.search(r"(\d+)$", str(lts))
    if not m:
        return False
    sub = m.group(1)
    original = wf_path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)

    # 1) job name: render display_sub when the entry carries one
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("name:") and "${{ matrix.sub_level }}" in line \
                and "display_sub" not in line:
            lines[i] = line.replace("${{ matrix.sub_level }}",
                                    "${{ matrix.display_sub || matrix.sub_level }}")
            break

    # 2) X/lts matrix entry: set/update its display_sub field
    _, lts_span = _matrix_items(lines, wf_path.name, require_x=True)
    want = f'{FIELD_INDENT}display_sub: "{sub}"\n'
    for i in range(lts_span.start, lts_span.stop):
        if "display_sub:" in lines[i]:
            lines[i] = want
            break
    else:
        lines.insert(lts_span.stop, want)

    # 3) uses: pass display_sub through to build.yml
    for i, line in enumerate(lines):
        if re.search(r"^\s*sub_level: \$\{\{ matrix\.sub_level \}\}\s*$", line):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if "display_sub" not in nxt:
                indent = line[: len(line) - len(line.lstrip())]
                lines.insert(i + 1, f"{indent}display_sub: ${{{{ matrix.display_sub || '' }}}}\n")
            break

    updated = "".join(lines)
    if updated == original:
        return False
    wf_path.write_text(updated, encoding="utf-8", newline="")
    return True


def _sync_dropdowns() -> int:
    if not WORKFLOW.exists():
        print(f"::error::workflow not found: {WORKFLOW}", file=sys.stderr)
        return 1
    text = WORKFLOW.read_text(encoding="utf-8")
    any_changed = False

    for key, rel in VERSIONS.items():
        data_file = ROOT / "data" / f"{rel}.json"
        if not data_file.exists():
            print(f"::error::data file not found: {data_file}", file=sys.stderr)
            return 1
        data = json.loads(data_file.read_text(encoding="utf-8"))
        options = build_options(data)
        block = "".join(f'{ITEM_INDENT}"{option}"\n' for option in options)

        # options list of this input: everything between the `options:` line
        # and the next non-item line (or EOF)
        pattern = re.compile(
            rf"(?m)^      sub_level_{key}:\n"
            rf"(?:        [^\n]*\n)*?"
            rf"        options:\n"
            rf"((?:          - \"[^\"]*\"\n)+)"
        )
        match = pattern.search(text)
        if match is None:
            print(f"::error::sub_level_{key} options block not found in kernel-custom.yml",
                  file=sys.stderr)
            return 1
        if match.group(1) == block:
            print(f"sub_level_{key}: unchanged ({len(options)} options)")
            continue
        text = text[: match.start(1)] + block + text[match.end(1):]
        any_changed = True
        print(f"sub_level_{key}: updated ({len(options)} options)")

    if any_changed:
        WORKFLOW.write_text(text, encoding="utf-8", newline="\n")
        print("kernel-custom.yml choices regenerated.")
    else:
        print("kernel-custom.yml choices already up-to-date.")
    return 0


def _update_matrix(data: dict, wf_path: Path) -> None:
    changed, added, _ = sync_matrix_file(data, wf_path)
    if changed:
        for entry in added:
            print(f"{wf_path.name}: + {entry}")
        print(f"{wf_path.name}: matrix updated (+{len(added)} new sub-levels)")
    else:
        print(f"{wf_path.name}: matrix unchanged (no new sub-levels)")


def _update_display(data: dict, wf_path: Path) -> None:
    if sync_lts_display(data, wf_path):
        print(f"{wf_path.name}: X/lts display name updated to {data.get('lts')}")
    else:
        print(f"{wf_path.name}: X/lts display name unchanged")


def _sync_per_version(stage: str, update: Callable[[dict, Path], None]) -> int:
    for rel, wf_name in MATRIX_FILES.items():
        data_file = ROOT / "data" / f"{rel}.json"
        wf_path = ROOT / ".github" / "workflows" / wf_name
        if not data_file.exists() or not wf_path.exists():
            print(f"::error::{stage} sync skipped, missing: {data_file} or {wf_path}",
                  file=sys.stderr)
            return 1
        data = json.loads(data_file.read_text(encoding="utf-8"))
        try:
            update(data, wf_path)
        except ValueError as exc:
            print(f"::error::{exc}", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    # Finish all matrices before changing any display names. Stop on the first error.
    if _sync_dropdowns():
        return 1
    if _sync_per_version("matrix", _update_matrix):
        return 1
    return _sync_per_version("lts display", _update_display)


if __name__ == "__main__":
    sys.exit(main())
