"""Chrome based OCR.

Strategy:
 0. Chrome's own OCR library (Screen AI, the OCR of Chrome's PDF viewer), called
    directly when Chrome has downloaded it: very accurate, offline, Indian scripts too.
 1. Chrome / Edge "TextDetector" (Shape Detection API): the page image is served
    from a private 127.0.0.1 web server to a headless browser started with
    --enable-experimental-web-platform-features; the browser posts the result back.
 2. Chrome builds that report "Text Detection not implemented" (current Windows
    builds) fall back to the Windows OCR engine (Windows.Media.Ocr), the engine
    Chromium's text detector uses on Windows, through winocr.ps1.
"""
from __future__ import annotations

import http.server
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

from .base import OcrEngine, OcrError, run_process
from .indic import INDIC, is_indic
from .screenai import ScreenAi, find_library, lines_to_text

log = logging.getLogger(__name__)
from .base import bg_flags  # no window; priority of OCR settings, Performance
WINOCR_SCRIPT = Path(__file__).with_name("winocr.ps1")

# tesseract code -> BCP-47 tag for Windows OCR
WIN_LANG = {"eng": "en-US", "fra": "fr-FR", "deu": "de-DE", "spa": "es-ES",
            "ita": "it-IT", "por": "pt-PT", "rus": "ru", "ara": "ar", "jpn": "ja",
            "kor": "ko", "chi_sim": "zh-Hans", "chi_tra": "zh-Hant", "pol": "pl",
            "tur": "tr", "nld": "nl", "swe": "sv", "dan": "da", "nor": "nb", "fin": "fi",
            "ces": "cs", "ell": "el", "hun": "hu", "ron": "ro", "ukr": "uk"}

_PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><title>sharada-ocr</title></head>
<body><script>
(async () => {
  let out;
  try {
    if (!('TextDetector' in window)) throw new Error('TextDetector API not available');
    const r = await fetch('/image.png');
    const bmp = await createImageBitmap(await r.blob());
    const res = await new TextDetector().detect(bmp);
    out = {ok: true, items: res.map(x => ({t: x.rawValue, x: x.boundingBox.x,
           y: x.boundingBox.y, w: x.boundingBox.width, h: x.boundingBox.height}))};
  } catch (e) { out = {ok: false, error: String(e)}; }
  await fetch('/result', {method: 'POST', body: JSON.stringify(out)});
})();
</script></body></html>"""


def find_chrome(configured: str = "") -> Optional[str]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    cands = [configured,
             os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
             os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
             os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
             os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
             os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
             shutil.which("chrome") or "", shutil.which("msedge") or ""]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def _lines_from_items(items: list[dict]) -> str:
    """Order detected boxes top-to-bottom, left-to-right and join them into lines."""
    items = sorted(items, key=lambda i: (i["y"], i["x"]))
    lines: list[list[dict]] = []
    for it in items:
        mid = it["y"] + it["h"] / 2
        for line in lines:
            ref = line[0]
            if ref["y"] <= mid <= ref["y"] + ref["h"]:
                line.append(it)
                break
        else:
            lines.append([it])
    return "\n".join(" ".join(i["t"] for i in sorted(l, key=lambda i: i["x"])) for l in lines)


class ChromeOcrEngine(OcrEngine):
    key = "chrome"
    title = "Chrome OCR (offline, Chrome's own OCR)"
    _detector_supported: Optional[bool] = None    # cached per process

    def chrome(self) -> Optional[str]:
        return find_chrome(self.ocr.get("chrome_path", ""))

    def wants_preprocessing(self) -> bool:
        return not ScreenAi.available()      # Chrome's OCR prepares the image itself

    def check(self) -> tuple[bool, str]:
        lib = find_library() if sys.platform == "win32" else None
        if lib:
            return True, (f"Chrome's OCR library {lib.name} (offline; English, Indian scripts "
                          "and many more)")
        chrome = self.chrome()
        parts = []
        if chrome:
            parts.append(f"Browser: {chrome}")
        else:
            parts.append("Chrome/Edge not found")
        if ChromeOcrEngine._detector_supported is False:
            parts.append("browser text detector unavailable, using Windows OCR")
        if self._indic_only():
            return False, ("Chrome's OCR library is not on this computer, and Windows OCR "
                           "cannot read " +
                           ", ".join(INDIC[l].english for l in self._indic_only()) + ". In "
                           "Google Chrome open Settings, Accessibility and turn on the option to "
                           "read text in PDF files (Chrome then downloads its OCR), or use "
                           "Tesseract.")
        if sys.platform == "win32" and WINOCR_SCRIPT.exists():
            return True, "; ".join(parts)
        if chrome:
            return True, "; ".join(parts)
        return False, "Neither Chrome/Edge nor Windows OCR is available."

    # ---------------------------------------------------------------
    def _indic_only(self) -> list[str]:
        langs = [l for l in (self.ocr.get("languages") or []) if l != "auto"]
        return [l for l in langs if is_indic(l)] if langs and all(is_indic(l) for l in langs) else []

    def recognize(self, image) -> str:
        if ScreenAi.available():
            try:
                return self._recognize_screen_ai(image)
            except RuntimeError as exc:
                log.warning("Chrome OCR library failed (%s); trying other ways", exc)
        indic = self._indic_only()
        if indic and ChromeOcrEngine._detector_supported is not True:
            names = ", ".join(INDIC[l].english for l in indic)
            raise OcrError(f"Chrome / Windows OCR cannot read {names}. Choose Tesseract (offline) "
                           "or Google Vision in the OCR menu, OCR engine.")
        if ChromeOcrEngine._detector_supported is not False and self.chrome():
            try:
                text = self._recognize_browser(image)
                ChromeOcrEngine._detector_supported = True
                return text
            except _NotSupported as exc:
                log.info("browser TextDetector not supported (%s); using Windows OCR", exc)
                ChromeOcrEngine._detector_supported = False
        return self._recognize_windows(image)

    last_models: list = []
    last_confidence: float = -1.0

    def _recognize_screen_ai(self, image) -> str:
        lines = ScreenAi.recognize_lines(image)
        by_tag = {l.bcp47: c for c, l in INDIC.items()}
        langs: list[str] = []
        for l in lines:
            code = by_tag.get(l["lang"], "eng" if l["lang"] == "en" else "")
            if code and code not in langs:
                langs.append(code)
        confs = [l["conf"] for l in lines if l["conf"] >= 0]
        text = lines_to_text(lines)
        deva = [c for c in langs if c in INDIC and INDIC[c].script == "Devanagari"]
        if deva:                    # the library tells Hindi from Marathi only; Sanskrit too
            from .indic import guess_devanagari_language
            pref = self.ocr.get("devanagari_language", "auto")
            lang = guess_devanagari_language(text) if pref == "auto" else pref
            langs = [lang if c == deva[0] else c for c in langs if c not in deva[1:]]
        self.last_models = langs
        self.last_confidence = 100.0 * sum(confs) / len(confs) if confs else -1.0
        return text

    def _recognize_browser(self, image) -> str:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, "PNG")
        png = buf.getvalue()
        result: dict = {}
        done = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body, ctype = (png, "image/png") if self.path.startswith("/image") else \
                    (_PAGE, "text/html; charset=utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    result.update(json.loads(self.rfile.read(n).decode("utf-8")))
                except Exception as exc:
                    result.update(ok=False, error=str(exc))
                self.send_response(204)
                self.end_headers()
                done.set()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        profile = tempfile.mkdtemp(prefix="sharada_chrome_")
        proc = None
        try:
            proc = subprocess.Popen(
                [self.chrome(), "--headless=new", "--disable-gpu", "--no-first-run",
                 "--no-default-browser-check", "--disable-extensions",
                 "--enable-experimental-web-platform-features", f"--user-data-dir={profile}",
                 f"http://127.0.0.1:{server.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=bg_flags())
            if not done.wait(int(self.ocr.get("chrome_timeout", 60))):
                raise OcrError("Chrome OCR timed out")
        finally:
            if proc:
                proc.kill()
                try:
                    proc.wait(10)
                except Exception:
                    pass
            server.shutdown()
            server.server_close()
            shutil.rmtree(profile, ignore_errors=True)
        if not result.get("ok"):
            err = result.get("error", "unknown error")
            if "not implemented" in err.lower() or "not available" in err.lower():
                raise _NotSupported(err)
            raise OcrError("Chrome OCR: " + err)
        return _lines_from_items(result.get("items", []))

    def _recognize_windows(self, image) -> str:
        if sys.platform != "win32":
            raise OcrError("Windows OCR is only available on Windows.")
        langs = self.ocr.get("languages") or ["eng"]
        tag = next((WIN_LANG[l] for l in langs if l in WIN_LANG), "")
        fd, png = tempfile.mkstemp(suffix=".png", prefix="sharada_winocr_")
        os.close(fd)
        try:
            img = image.convert("RGB")
            if max(img.size) > 9000:
                img.thumbnail((9000, 9000))
            img.save(png, "PNG")
            cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(WINOCR_SCRIPT), "-ImagePath", png]
            if tag:
                cmd += ["-Language", tag]
            r = run_process(cmd, self.cancel, 300)
            if r.returncode != 0:
                raise OcrError("Windows OCR failed: " + r.stderr.decode("utf-8", "replace")[:400])
            return r.stdout.decode("utf-8", "replace").lstrip("\ufeff")
        finally:
            try:
                os.remove(png)
            except OSError:
                pass


class _NotSupported(Exception):
    pass
