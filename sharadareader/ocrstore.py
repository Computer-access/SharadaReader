"""Recognised pages kept on disk, so OCR can be paused and continued later.

Every page OCR reads is saved (a few kilobytes of text) in the user's local data folder,
under a key made from the file's size and its first and last 64 KB: the same book is found
again after it is closed, renamed or moved. When the book is opened again its recognised
pages are there at once, and a paused job remembers the pages it still had to read.

<local data>\\ocr-results\\<key>\\
    state.json      {"name", "size", "pages", "queue": [page indices still to read],
                     "updated": time, "checked": [pages the reader has corrected],
                     "correct_at": page where correcting stopped (absent: none)}
    p00012.json     the blocks of page 13 (with the reader's corrections, once corrected)

Correcting the recognised text beside the page image works the same way: every corrected page
is written here when the reader leaves it, with the pages marked as corrected and the page
where correcting stopped, so it can go on there after the book is closed and opened again.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

from .document import Block

log = logging.getLogger(__name__)

KEEP_DAYS = 365            # books not opened for a year are forgotten
_FIELDS = ("kind", "text", "level", "align", "flags")


def store_root() -> Path:
    home = os.environ.get("SHARADA_HOME")          # a separate settings folder (tests)
    if home:
        return Path(home) / "ocr-results"
    from .config import local_data_dir
    return local_data_dir().parent / "ocr-results"


def book_key(path: str) -> str:
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(p, "rb") as fh:
        h.update(fh.read(65536))
        if size > 65536:
            fh.seek(max(65536, size - 65536))
            h.update(fh.read(65536))
    return h.hexdigest()[:24]


def _block_to_json(b: Block) -> dict:
    d = {k: getattr(b, k) for k in _FIELDS}
    if b.rows:
        d["rows"] = b.rows
    if b.runs:
        d["runs"] = b.runs
    if b.gap:
        d["gap"] = b.gap
    return d


def _block_from_json(d: dict) -> Block:
    b = Block(str(d.get("kind") or "P"), str(d.get("text") or ""), int(d.get("level") or 0),
              str(d.get("align") or "l"), int(d.get("flags") or 0))
    if d.get("rows"):
        b.rows = [[str(c) for c in r] for r in d["rows"]]
    if d.get("runs"):
        b.runs = [[str(t), int(f)] for t, f in d["runs"]]
    b.gap = int(d.get("gap") or 0)
    return b


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


class BookStore:
    """The saved OCR of one book. Every method swallows disk errors: OCR goes on without it."""

    def __init__(self, path: str, page_count: int, root: Path | None = None):
        self.ok = False
        self.page_count = page_count
        self.name = Path(path).name
        try:
            self.dir = (root or store_root()) / book_key(path)
            self.ok = True
        except OSError:
            log.debug("no OCR store for %s", path, exc_info=True)

    # -------------------------------------------------------------- pages
    def save_page(self, index: int, blocks: list[Block]) -> None:
        if not self.ok:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            _write_json(self.dir / f"p{index:05d}.json", [_block_to_json(b) for b in blocks])
            state = self.state()
            queue = [i for i in state.get("queue", []) if i != index]
            self._write_state(queue=queue)
        except OSError:
            log.debug("could not save OCR of page %d", index + 1, exc_info=True)

    def pages(self) -> dict[int, list[Block]]:
        """Page index -> recognised blocks, for every page saved."""
        out: dict[int, list[Block]] = {}
        if not self.ok or not self.dir.is_dir():
            return out
        for f in sorted(self.dir.glob("p*.json")):
            try:
                i = int(f.stem[1:])
                if 0 <= i < self.page_count:
                    out[i] = [_block_from_json(d) for d in json.loads(f.read_text("utf-8"))]
            except (OSError, ValueError, TypeError, AttributeError):
                log.debug("skipped %s", f, exc_info=True)
        return out

    # -------------------------------------------------------------- paused job
    def state(self) -> dict:
        if not self.ok:
            return {}
        try:
            data = json.loads((self.dir / "state.json").read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, **changes) -> None:
        """Write state.json with `changes` (queue, checked, correct_at); the rest is kept."""
        state = self.state()
        state.update(changes)
        out = {"name": self.name, "pages": self.page_count, "updated": time.time(),
               "queue": self._pages_in(state.get("queue"))}
        checked = self._pages_in(state.get("checked"))
        if checked:
            out["checked"] = sorted(set(checked))
        at = state.get("correct_at")
        if isinstance(at, int) and 0 <= at < self.page_count:
            out["correct_at"] = at
        _write_json(self.dir / "state.json", out)

    def _pages_in(self, values) -> list[int]:
        out = []
        for i in values or []:
            try:
                i = int(i)
            except (TypeError, ValueError):
                continue
            if 0 <= i < self.page_count:
                out.append(i)
        return out

    def paused(self) -> list[int]:
        """The pages a paused job still had to recognise (empty: nothing paused)."""
        return self._pages_in(self.state().get("queue"))

    def pause(self, queue: list[int]) -> None:
        if not self.ok:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_state(queue=list(queue))
        except OSError:
            log.debug("could not save the paused OCR", exc_info=True)

    def touch(self) -> None:
        """The book was opened: keep its saved OCR (see tidy)."""
        if self.ok and (self.dir / "state.json").is_file():
            try:
                self._write_state()
            except OSError:
                pass

    def clear_pause(self) -> None:
        if self.ok and self.paused():
            try:
                self._write_state(queue=[])
            except OSError:
                pass

    # -------------------------------------------------------------- correcting
    def checked(self) -> set[int]:
        """The pages the reader has marked as corrected."""
        return set(self._pages_in(self.state().get("checked")))

    def set_checked(self, index: int, done: bool = True) -> None:
        if not self.ok:
            return
        pages = self.checked()
        if done:
            pages.add(index)
        else:
            pages.discard(index)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_state(checked=sorted(pages))
        except OSError:
            log.debug("could not save the corrected pages", exc_info=True)

    def correcting_at(self) -> int | None:
        """The page where correcting stopped (None: it was not stopped part way)."""
        at = self.state().get("correct_at")
        return at if isinstance(at, int) and 0 <= at < self.page_count else None

    def set_correcting_at(self, index: int | None) -> None:
        if not self.ok:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_state(correct_at=index)
        except OSError:
            log.debug("could not save where correcting stopped", exc_info=True)

    def forget(self) -> None:
        """Remove everything saved for this book."""
        if self.ok and self.dir.is_dir():
            shutil.rmtree(self.dir, ignore_errors=True)


def tidy(root: Path | None = None, days: int = KEEP_DAYS) -> None:
    """Forget books whose OCR was not used for a long time (run now and then)."""
    root = root or store_root()
    if not root.is_dir():
        return
    limit = time.time() - days * 86400
    for d in root.iterdir():
        try:
            if d.is_dir() and max((f.stat().st_mtime for f in d.iterdir()), default=0) < limit:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
