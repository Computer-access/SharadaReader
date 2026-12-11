"""Check for a newer Sharada Reader on GitHub Releases and download its setup.

Releases are made on github.com/Computer-access/SharadaReader with the tag v<APP_VERSION>; the
build attaches SharadaReader-<version>-setup.exe. The check asks GitHub's API for the latest
release (drafts and pre-releases are left out); nothing about the user or their documents is sent.
The Microsoft Store package is updated by the Store, so it does not check here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .config import APP_VERSION

log = logging.getLogger(__name__)

REPO = "Computer-access/SharadaReader"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = f"SharadaReader/{APP_VERSION} (update check)"
DAY = 24 * 60 * 60
NOTES_MAX = 4000


class UpdateError(Exception):
    pass


class UpdateCancelled(UpdateError):
    pass


@dataclass
class Release:
    version: str                # 4.6.0
    name: str                   # the release title
    notes: str                  # what's new, as written on the release
    page: str                   # the release's page on GitHub
    setup_name: str = ""        # SharadaReader-4.6.0-setup.exe ("" when none is attached)
    setup_url: str = ""
    setup_size: int = 0
    sha256: str = ""            # from GitHub's asset digest, when it gives one

    def newer_than(self, version: str = APP_VERSION) -> bool:
        return parse_version(self.version) > parse_version(version)


def parse_version(text: str) -> tuple[int, ...]:
    """"v4.6.0" -> (4, 6, 0); text after the numbers (4.6.0-beta) is ignored."""
    m = re.match(r"\s*[vV]?(\d+(?:\.\d+)*)", text or "")
    if not m:
        return ()
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def parse_release(data: dict) -> Release:
    tag = str(data.get("tag_name") or "")
    if not parse_version(tag):
        raise UpdateError(f"The latest release has no version number (tag {tag!r}).")
    version = ".".join(str(p) for p in parse_version(tag))
    notes = str(data.get("body") or "").replace("\r\n", "\n").strip()
    if len(notes) > NOTES_MAX:
        notes = notes[:NOTES_MAX].rstrip() + "\n..."
    rel = Release(version=version, name=str(data.get("name") or tag), notes=notes,
                  page=str(data.get("html_url") or RELEASES_PAGE))
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith("-setup.exe") and url.startswith("https://"):
            digest = str(asset.get("digest") or "")
            rel.setup_name, rel.setup_url = name, url
            rel.setup_size = int(asset.get("size") or 0)
            rel.sha256 = digest[7:].lower() if digest.lower().startswith("sha256:") else ""
            break
    return rel


def latest_release(timeout: int = 20) -> Release:
    req = urllib.request.Request(LATEST_API, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except OSError as exc:              # URLError, HTTPError and timeouts are OSErrors
        raise UpdateError(f"GitHub could not be reached: {exc}") from exc
    except ValueError as exc:
        raise UpdateError("GitHub sent an answer that could not be read.") from exc
    return parse_release(data)


def is_due(general: dict, now: float | None = None) -> bool:
    """Check automatically now? Only when turned on, and at most once a day."""
    if not general.get("check_updates"):
        return False
    now = time.time() if now is None else now
    last = float(general.get("last_update_check") or 0)
    return not (0 <= now - last < DAY)


def worth_telling(rel: Release, general: dict, automatic: bool) -> bool:
    """A newer version, and (for the automatic check) not one the user chose to skip."""
    if not rel.newer_than():
        return False
    return not (automatic and general.get("skip_update_version") == rel.version)


def downloads_dir() -> Path:
    d = Path.home() / "Downloads"
    return d if d.is_dir() else Path.home()


def download_setup(rel: Release, progress: Optional[Callable[[int, int], None]] = None,
                   cancel: Optional[threading.Event] = None, folder: Path | None = None,
                   timeout: int = 60) -> Path:
    """Download the release's setup into Downloads and check its size and SHA-256."""
    if not rel.setup_url:
        raise UpdateError("This release has no setup file to download.")
    dest = (folder or downloads_dir()) / Path(rel.setup_name).name
    tmp = dest.with_name(dest.name + ".part")
    sha = hashlib.sha256()
    done = 0
    req = urllib.request.Request(rel.setup_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or rel.setup_size or 0)
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateCancelled("The download was stopped.")
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if rel.setup_size and done != rel.setup_size:
            raise UpdateError(f"The download is incomplete ({done} of {rel.setup_size} bytes).")
        if rel.sha256 and sha.hexdigest() != rel.sha256:
            raise UpdateError("The downloaded file is not the one on GitHub (its SHA-256 differs).")
        tmp.replace(dest)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise UpdateError(f"The download failed: {exc}") from exc
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    log.info("downloaded %s (%d bytes) to %s", rel.setup_name, done, dest)
    return dest
