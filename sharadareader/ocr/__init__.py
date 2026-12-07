"""OCR engines and the page recognition pipeline."""
from __future__ import annotations

import logging
import threading
import unicodedata

from .. import native
from ..document import Block, parse
from .base import OcrCancelled, OcrEngine, OcrError
from .chrome_ocr import ChromeOcrEngine
from .cloud import AzureVisionEngine, ClaudeEngine, GeminiEngine, SarvamEngine
from .google_vision import GoogleVisionEngine
from .indic import clean_indic, is_indic
from .preprocess import prepare
from .screenai import ScreenAi
from .tesseract import TesseractEngine

log = logging.getLogger(__name__)

# Simplest first (menus and OCR settings show them in this order): the offline engines that need no key,
# then the online services from the simplest to set up; Azure, which needs a key and an endpoint, last.
ENGINES = {
    ChromeOcrEngine.key: ChromeOcrEngine,
    TesseractEngine.key: TesseractEngine,
    GeminiEngine.key: GeminiEngine,
    SarvamEngine.key: SarvamEngine,
    ClaudeEngine.key: ClaudeEngine,
    GoogleVisionEngine.key: GoogleVisionEngine,
    AzureVisionEngine.key: AzureVisionEngine,
}
ENGINE_TITLES = {k: v.title for k, v in ENGINES.items()}


def create_engine(config, key: str | None = None) -> OcrEngine:
    key = key or config["ocr"].get("engine", "tesseract")
    if key == "chrome" and not ScreenAi.available():
        # Windows OCR cannot read any Indian script: for automatic or Indian languages use
        # Tesseract when it is installed (Chrome's own OCR library reads them all).
        langs = config["ocr"].get("languages") or ["auto"]
        if any(l == "auto" or is_indic(l) for l in langs):
            tess = TesseractEngine(config)
            if tess.exe():
                log.info("Chrome OCR cannot read Indian scripts; using Tesseract")
                return tess

    return ENGINES.get(key, TesseractEngine)(config)

class _EdgeLines:
    """Top and bottom lines of the pages recognised in the open book: running headers and
    footers repeat from page to page, so a short edge line that resembles one seen on another
    page is a header (the page number in it changes, the title does not)."""
    MAX_PAGES = 40

    def __init__(self):
        self.lock = threading.Lock()
        self.pages: dict = {}

    def reset(self):
        with self.lock:
            self.pages.clear()

    def known(self, page) -> list[str]:
        with self.lock:
            return [l for p, lines in self.pages.items() if p != page for l in lines]

    def remember(self, page, text: str):
        lines = [l.strip() for l in text.splitlines() if sum(c.isalpha() for c in l) >= 3]
        with self.lock:
            self.pages.pop(page, None)
            self.pages[page] = lines[:2] + lines[-2:] if len(lines) > 4 else lines
            while len(self.pages) > self.MAX_PAGES:
                self.pages.pop(next(iter(self.pages)))


EDGE_LINES = _EdgeLines()


def reset_book_memory():
    """Call when another book is opened."""
    TesseractEngine.reset_memory()
    EDGE_LINES.reset()


def furniture_flags(config) -> int:
    o = config["ocr"]
    return ((native.NativeLib.FURN_NUMBERS if o.get("remove_page_numbers", True) else 0) |
            (native.NativeLib.FURN_HEADERS if o.get("remove_page_headers", True) else 0))


class ConfigView:
    """A changed copy of the settings, used for one OCR job (never saved)."""

    def __init__(self, data: dict):
        self.data = data

    def __getitem__(self, section: str) -> dict:
        return self.data.setdefault(section, {})

    def save(self):
        pass


# OCR settings, General, OCR accuracy: the image settings of the two presets
ACCURACY_PRESETS = {
    "recommended": {"contrast": True, "auto_invert": True, "deskew": True, "denoise": True,
                    "sharpen": False, "binarize": False, "min_dpi": 300, "retry": True},
    "fast": {"contrast": True, "auto_invert": True, "deskew": False, "denoise": False,
             "sharpen": False, "binarize": False, "dpi": 200, "retry": False},
}


def job_config(config, image: bool = False) -> ConfigView:
    """The settings of one OCR job: the accuracy preset applied, and for opened image files
    the settings of Preferences, Images."""
    import copy
    data = copy.deepcopy(config.data)
    o = data["ocr"]
    preset = dict(ACCURACY_PRESETS.get(o.get("accuracy", "recommended"), {}))
    if preset:
        min_dpi = preset.pop("min_dpi", 0)
        o["retry_low_confidence"] = preset.pop("retry")
        o.update(preset)
        o["dpi"] = max(int(o.get("dpi", 300)), min_dpi) if min_dpi else o["dpi"]
    view = ConfigView(data)
    return image_config(view) if image else view


def image_config(config) -> ConfigView:
    """OCR settings for opened image files (Preferences, Images)."""
    import copy
    data = copy.deepcopy(config.data)
    im, o = data.get("images", {}), data["ocr"]
    if im.get("engine", "default") in ENGINES:
        o["engine"] = im["engine"]
    kind = im.get("kind", "auto")
    if kind == "photo":                 # photos and screenshots: text anywhere on the image
        o.update(psm=11, binarize=False, contrast=True, auto_invert=True)
    elif kind == "document":
        o["psm"] = 3
    o["image_kind"] = kind
    o["detect_rotation"] = bool(im.get("detect_rotation", True))
    return ConfigView(data)


def _upright(image, config):
    """Turn a sideways or upside-down image (Tesseract orientation detection)."""
    if not config["ocr"].get("detect_rotation"):
        return image
    exe = TesseractEngine(config).exe()
    if not exe:
        return image
    from .tesseract import osd_rotation
    rot = osd_rotation(exe, image)
    if rot:
        log.info("image turned by %d degrees", rot)
        return image.rotate(-rot, expand=True, fillcolor="white")
    return image


def recognize_image(image, config, engine: OcrEngine, page=None) -> list[Block]:
    """OCR one PIL image and return structured blocks. `page` (index in the book) lets
    running headers be recognised by comparison with the other pages."""
    image = _upright(image, config)
    img = prepare(image, config["ocr"]) if engine.wants_preprocessing() else image
    text = engine.recognize(img)
    o = config["ocr"]
    conf = float(getattr(engine, "last_confidence", -1))
    if o.get("retry_low_confidence") and engine.key == "tesseract" and 0 <= conf < 70:
        # read badly (old print, faint scan): a second time in black and white, sharpened
        alt = dict(o, binarize=True, sharpen=True, contrast=True)
        try:
            text2 = engine.recognize(prepare(image, alt))
            conf2 = float(getattr(engine, "last_confidence", -1))
            if conf2 > conf + 2:
                log.info("second reading is better (%.0f%% instead of %.0f%%)", conf2, conf)
                text = text2
            else:
                engine.last_confidence = conf
        except OcrCancelled:
            raise
        except OcrError:
            log.debug("second reading failed", exc_info=True)
    if o.get("image_kind") == "auto" and engine.key == "tesseract" and len(text.split()) < 4:
        psm = o.get("psm", 3)                 # little found: try "sparse text" (photos)
        o["psm"] = 11
        try:
            sparse = engine.recognize(img)
        finally:
            o["psm"] = psm
        if len(sparse.split()) > len(text.split()):
            text = sparse
    lib = native.lib()
    if config["general"].get("clean_ocr_text", True):
        text = clean_indic(lib.clean_ocr_text(text))    # purification for Indian scripts
    else:
        text = unicodedata.normalize("NFC", text)
    flags = furniture_flags(config)
    if flags:
        known = EDGE_LINES.known(page)
        EDGE_LINES.remember(page, text)
        text = lib.strip_page_furniture(text, flags, known)
    return parse(lib.analyze_text(text))


def recognize_page(doc, index: int, config, engine: OcrEngine) -> list[Block]:
    image = doc.render_image(index, int(config["ocr"].get("dpi", 300)))
    if image is None:
        raise OcrError("This page has no image that can be recognised.")
    log.info("OCR page %d of %s with %s", index + 1, doc.path, engine.key)
    return recognize_image(image, config, engine, page=index)


__all__ = ["ENGINES", "ENGINE_TITLES", "OcrCancelled", "OcrEngine", "OcrError",
           "create_engine", "furniture_flags", "image_config", "job_config", "recognize_image",
           "recognize_page",
           "reset_book_memory"]
