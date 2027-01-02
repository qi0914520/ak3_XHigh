"""Select FinaSU's unsupported Path Hide implementation without modifying SUSFS."""

import re
from pathlib import Path


SOURCE = Path("KernelSU/kernel/feature/path_hide.c")
# Older releases check only ARM64. Newer trees also check openat2 and
# exclude SUS_PATH and vendor compatibility modes such as KSU_NO_LSM_HOOKS.
GUARD = re.compile(
    r"#if\s+defined\(__aarch64__\)"
    r"(?:\s*&&\s*defined\(__NR_openat2\))?"
    r"(?:\s*&&\s*!defined\((?:CONFIG_KSU_SUSFS_SUS_PATH|KSU_[A-Z0-9_]+)\))*"
)
DISABLED = "#if 0 /* Standalone FinaSU Path Hide disabled */"
DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")


def find_fallback(lines: list[str], guard: int) -> str:
    """Return only the matching #else branch, ignoring nested backend guards."""
    depth = 0
    start = None
    for i in range(guard + 1, len(lines)):
        match = DIRECTIVE.match(lines[i])
        if not match:
            continue
        kind = match[1]
        if start is not None:
            # The unsupported implementation must provide unconditional stubs.
            return "\n".join(lines[start:i]) if kind == "endif" else ""
        if kind in ("if", "ifdef", "ifndef"):
            depth += 1
        elif depth:
            if kind == "endif":
                depth -= 1
        elif kind == "else":
            start = i + 1
        else:
            break  # Missing #else or an unexpected #elif.
    return ""


def main() -> None:
    if not SOURCE.is_file():  # Older releases have no standalone Path Hide.
        return

    # Keep continued lines intact for writing. Unfold only for recognition.
    lines = re.split(r"(?<!\\)\n", SOURCE.read_text(encoding="utf-8"))
    matches = [
        i for i, line in enumerate(lines)
        if line == DISABLED or GUARD.fullmatch(line.replace("\\\n", "").strip())
    ]
    if len(matches) != 1:
        raise SystemExit("::error::Expected exactly one FinaSU Path Hide guard")
    guard = matches[0]

    # Keep the upstream status API and lifecycle stubs required by the driver.
    fallback = find_fallback(lines, guard)
    required = (
        "ksu_path_hide_handle(", "cmd->supported = 0;", "return -EOPNOTSUPP;",
        "ksu_path_hide_init(", "ksu_path_hide_exit(",
    )
    if not all(marker in fallback for marker in required):
        raise SystemExit("::error::Unexpected FinaSU path_hide.c fallback layout")

    if lines[guard] != DISABLED:
        lines[guard] = DISABLED
        SOURCE.write_text("\n".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
