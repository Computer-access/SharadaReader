"""Raise Sharada Reader's version number in every place that holds it.

Used by bump_version.cmd:  python tools\\bump_version.py 4.6.0
  - sharadareader/config.py         APP_VERSION = "4.6.0"
  - native/src/sharada_common.c     #define SHARADA_VERSION "4.6.0"
  - CHANGELOG.md                    "## 4.6.0 - <today>" (an "unreleased" section on top is renamed)
The new number must look like 4.6.0 and be higher than the current one.
"""
from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "sharadareader" / "config.py"
NATIVE = ROOT / "native" / "src" / "sharada_common.c"
CHANGELOG = ROOT / "CHANGELOG.md"
FILES = (CONFIG, NATIVE, CHANGELOG)

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
CONFIG_RE = re.compile(r'^(APP_VERSION\s*=\s*")([^"]+)(")', re.M)
NATIVE_RE = re.compile(r'^(#define\s+SHARADA_VERSION\s+")([^"]+)(")', re.M)
HEADING_RE = re.compile(r"^## [^\r\n]*", re.M)
UNRELEASED_RE = re.compile(r"^## (?:\S+ - )?unreleased\s*$", re.I)


class BumpError(Exception):
    pass


def parse(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def current_version(root: Path = ROOT) -> str:
    match = CONFIG_RE.search(_read(root / CONFIG.relative_to(ROOT)))
    if not match:
        raise BumpError("APP_VERSION was not found in sharadareader/config.py.")
    return match.group(2)


def check(new: str, old: str) -> None:
    if not VERSION_RE.match(new):
        raise BumpError(f"{new!r} is not a version number. Type three numbers with dots, like 4.6.0.")
    if parse(new) <= parse(old):
        raise BumpError(f"{new} is not higher than the current version {old}.")


def _replace(text: str, pattern: re.Pattern, new: str, name: str) -> str:
    text, count = pattern.subn(lambda m: m.group(1) + new + m.group(3), text, count=1)
    if not count:
        raise BumpError(f"The version line was not found in {name}.")
    return text


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:   # keep CR LF or LF as it is
        return f.read()


def changelog(text: str, new: str, today: str) -> str:
    nl = "\r\n" if "\r\n" in text else "\n"
    heading = f"## {new} - {today}"
    first = HEADING_RE.search(text)
    if first and UNRELEASED_RE.match(first.group(0)):
        return text[:first.start()] + heading + text[first.end():]
    at = first.start() if first else len(text)
    before = text[:at] if first else text.rstrip("\r\n") + nl + nl
    return before + heading + nl + nl + text[at:]


def bump(new: str, root: Path = ROOT, today: str | None = None) -> str:
    """Write the new version into the three files; returns the old version."""
    old = current_version(root)
    check(new, old)
    today = today or datetime.date.today().isoformat()
    config, native, log = (root / f.relative_to(ROOT) for f in FILES)
    texts = {
        config: _replace(_read(config), CONFIG_RE, new, "sharadareader/config.py"),
        native: _replace(_read(native), NATIVE_RE, new, "native/src/sharada_common.c"),
        log: changelog(_read(log), new, today),
    }
    for path, text in texts.items():          # all read and checked before anything is written
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return old


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "--current":
        print(current_version())
        return 0
    if len(argv) != 2:
        print("Usage: python tools\\bump_version.py 4.6.0")
        return 2
    try:
        old = bump(argv[1].strip().lstrip("vV"))
    except (BumpError, OSError) as exc:
        print(f"[ERROR] {exc}")
        return 1
    print(f"[ok] version {old} changed to {argv[1].strip().lstrip('vV')} in config.py, sharada_common.c and CHANGELOG.md")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
