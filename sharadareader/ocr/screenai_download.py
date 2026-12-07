"""Downloads Chrome's OCR library (the "Screen AI Library" component) directly from Google's
component update server, the same way Google Chrome gets it, so Chrome does not have to be
opened or even installed.

1. Ask the update server (Omaha protocol 3.1, JSON) for the component; the answer gives the
   version, the download addresses, the size and the SHA-256 of the package.
2. Download the package (a CRX3 file, about 120 MB) over HTTPS and check its SHA-256.
3. A CRX3 file is a small signed header followed by a normal zip file; Python's zipfile reads it
   directly. It is unpacked into %LOCALAPPDATA%\\SharadaReader\\data\\screen_ai\\<version>,
   where find_library() in screenai.py looks too.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .base import OcrCancelled, OcrError, USER_AGENT, download

log = logging.getLogger(__name__)

APP_ID = "mfhmdacoffpmifoibamicehhklffanao"        # Chrome's "Screen AI Library" component
UPDATE_URL = "https://update.googleapis.com/service/update2/json"
CHROME_VERSION = "131.0.6778.86"                   # the Chrome version the request says it is
NEEDED = ("chrome_screen_ai.dll", "files_list_ocr.txt")

ProgressFn = Callable[..., None]


@dataclass
class Component:
    version: str
    url: str
    sha256: str
    size: int
    name: str


def library_root() -> Path:
    from ..config import local_data_dir
    return local_data_dir() / "screen_ai"


def request_body() -> dict:
    return {"request": {
        "@os": "win", "@updater": "chromiumcrx", "acceptformat": "crx3", "protocol": "3.1",
        "prodversion": CHROME_VERSION, "updaterversion": CHROME_VERSION,
        "requestid": "{%s}" % uuid.uuid4(), "sessionid": "{%s}" % uuid.uuid4(),
        "arch": "x64", "nacl_arch": "x86-64",
        "os": {"arch": "x86_64", "platform": "Windows", "version": "10.0"},
        "app": [{"appid": APP_ID, "version": "0.0.0.0", "updatecheck": {}}],
    }}


def parse_answer(raw: str) -> Component:
    """The update server's answer (it starts with )]}' against script inclusion) -> Component."""
    try:
        data = json.loads(raw[raw.index("{"):])
        check = data["response"]["app"][0]["updatecheck"]
    except (ValueError, KeyError, IndexError) as exc:
        raise OcrError(f"Google's update server gave an answer Sharada Reader does not understand ({exc})")
    if check.get("status") != "ok":
        raise OcrError(f"Google's update server has no Chrome OCR for this computer ({check.get('status')})")
    manifest = check["manifest"]
    package = manifest["packages"]["package"][0]
    bases = [u["codebase"] for u in check["urls"]["url"] if u.get("codebase", "").startswith("https://")]
    if not bases:
        raise OcrError("Google's update server gave no secure (https) download address")
    return Component(version=manifest["version"], url=bases[0] + package["name"],
                     sha256=package["hash_sha256"].lower(), size=int(package.get("size", 0)),
                     name=package["name"])


def check_latest(timeout: int = 30) -> Component:
    req = urllib.request.Request(UPDATE_URL, data=json.dumps(request_body()).encode("utf-8"),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_answer(resp.read().decode("utf-8", "replace"))


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def unpack(crx: Path, target: Path) -> Path:
    """Unpack a CRX3 file (header + zip) into target; returns target. Refuses paths that would
    leave the folder."""
    with open(crx, "rb") as fh:
        if fh.read(4) != b"Cr24":
            raise OcrError("The downloaded file is not a Chrome component (CRX)")
    tmp = target.with_name(target.name + ".unpacking")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(crx) as zf:                  # zipfile skips the CRX header by itself
        root = tmp.resolve()
        for info in zf.infolist():
            dest = (tmp / info.filename).resolve()
            if root not in dest.parents and dest != root:
                raise OcrError(f"Unsafe path in the package: {info.filename}")
        zf.extractall(tmp)
    missing = [n for n in NEEDED if not (tmp / n).is_file()]
    if missing:
        shutil.rmtree(tmp, ignore_errors=True)
        raise OcrError(f"The package has no {', '.join(missing)}")
    if target.exists():
        shutil.rmtree(target)
    tmp.replace(target)
    return target


def install(progress: Optional[ProgressFn] = None, cancel: Optional[threading.Event] = None,
            component: Optional[Component] = None) -> Path:
    """Download, check and unpack the newest Chrome OCR library. Returns its folder."""
    if progress:
        progress(0, 0, "Asking Google for Chrome OCR...")
    comp = component or check_latest()
    root = library_root()
    target = root / comp.version
    if all((target / n).is_file() for n in NEEDED):
        return target
    root.mkdir(parents=True, exist_ok=True)
    crx = root / comp.name
    if progress:
        progress(0, comp.size, f"Downloading Chrome OCR {comp.version}")
    download(comp.url, crx, (lambda d, t: progress(d, t or comp.size)) if progress else None, cancel,
             timeout=120)
    try:
        if cancel is not None and cancel.is_set():
            raise OcrCancelled("download cancelled")
        if progress:
            progress(comp.size, comp.size, "Checking the download...")
        got = sha256_of(crx)
        if got != comp.sha256:
            raise OcrError("The downloaded Chrome OCR is damaged (its SHA-256 does not match). Try again.")
        if progress:
            progress(comp.size, comp.size, "Unpacking Chrome OCR...")
        folder = unpack(crx, target)
    finally:
        crx.unlink(missing_ok=True)
    for old in root.iterdir():                        # older versions are not needed any more
        if old.is_dir() and old != target and not old.name.endswith(".unpacking"):
            shutil.rmtree(old, ignore_errors=True)
    log.info("Chrome OCR %s installed in %s", comp.version, folder)
    return folder
