"""Select FinaSU's unsupported Path Hide implementation without modifying SUSFS."""

from pathlib import Path


SOURCE = Path("KernelSU/kernel/feature/path_hide.c")
GUARDS = (
    "#if defined(__aarch64__)\n",
    # FinaSU v2.2.3 also excludes the standalone backend when SUS_PATH is enabled.
    "#if defined(__aarch64__) && !defined(CONFIG_KSU_SUSFS_SUS_PATH)\n",
)
DISABLED = "#if 0 /* Standalone FinaSU Path Hide disabled */\n"


def main() -> None:
    if not SOURCE.is_file():  # Older releases have no standalone Path Hide.
        return

    lines = SOURCE.read_text(encoding="utf-8").splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line in GUARDS or line == DISABLED]
    if len(matches) != 1:
        raise SystemExit("::error::Expected exactly one FinaSU Path Hide guard")
    guard = matches[0]

    # Keep the upstream status API and lifecycle stubs required by the driver.
    _, has_else, fallback = "".join(lines[guard:]).rpartition("\n#else\n")
    fallback, has_endif, _ = fallback.partition("\n#endif")
    required = ("cmd->supported = 0;", "return -EOPNOTSUPP;", "ksu_path_hide_init(", "ksu_path_hide_exit(")
    if not has_else or not has_endif or not all(marker in fallback for marker in required):
        raise SystemExit("::error::Unexpected FinaSU path_hide.c fallback layout")

    if lines[guard] != DISABLED:
        lines[guard] = DISABLED
        SOURCE.write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
