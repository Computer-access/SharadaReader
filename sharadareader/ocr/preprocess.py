"""Prepare page images for OCR: even out the light, bring small text to the size OCR reads best,
then the C core (gray, contrast, denoise, invert), straighten, and leave a white margin."""
from __future__ import annotations

import logging

from .. import native

log = logging.getLogger(__name__)

# text_line_height() measures the dense middle band of the letters, about the x-height.
# Tesseract reads best at an x-height of about 20-30 pixels.
TARGET_LINE = 24          # enlarge small text to this
SMALL_LINE = 13           # text lower than this is enlarged
MAX_ENLARGE = 3.0
MAX_PIXELS = 30_000_000   # never enlarge beyond this (memory, time)
MARGIN = 24               # white border: text touching the edge is often lost
UNEVEN = 28               # background brightness spread (0-255) that counts as uneven light


def flags_from_config(ocr: dict) -> int:
    f = 0
    if ocr.get("contrast"):
        f |= native.IMG_CONTRAST
    if ocr.get("binarize"):
        f |= native.IMG_BINARIZE
    if ocr.get("denoise"):
        f |= native.IMG_DENOISE
    if ocr.get("auto_invert"):
        f |= native.IMG_AUTOINVERT
    if ocr.get("sharpen"):
        f |= native.IMG_SHARPEN
    return f


def _background(gray):
    """The paper's brightness everywhere (text removed): a max filter on a small copy takes the
    letters away, a blur smooths it, and it is brought back to full size."""
    from PIL import Image, ImageFilter
    w, h = gray.size
    step = max(1, min(w, h) // 160)
    small = gray.resize((max(1, w // step), max(1, h // step)), Image.BOX)
    bg = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MaxFilter(5))
    bg = bg.filter(ImageFilter.GaussianBlur(4))
    return bg.resize((w, h), Image.BILINEAR)


def light_spread(gray) -> int:
    """How uneven the light is: brightness range of the background (0 = perfectly even)."""
    bg = _background(gray)
    lo, hi = bg.getextrema()
    return int(hi - lo)


def flatten_light(gray):
    """Removes shadows and light falling off to one side (camera photos, curved book pages):
    the text's darkness is measured against the paper right next to it, not against the page."""
    from PIL import ImageChops, ImageOps
    bg = _background(gray)
    ink = ImageChops.subtract(bg, gray)                  # how much darker than its own paper
    return ImageOps.autocontrast(ImageOps.invert(ink), cutoff=(0.5, 0.0))


def text_line_height(gray) -> float | None:
    """Median height of the text lines, from the darkness of every pixel row (works on straight,
    single- or multi-column pages; None when no lines are found)."""
    from PIL import Image
    w, h = gray.size
    if h < 20:
        return None
    column = gray.resize((1, h), Image.BOX)
    rows = list(getattr(column, "get_flattened_data", column.getdata)())
    paper = sorted(rows)[int(len(rows) * 0.9)]
    ink = [v < paper - 6 for v in rows]
    runs, n = [], 0
    for dark in ink + [False]:
        if dark:
            n += 1
        elif n:
            if n >= 3:
                runs.append(n)
            n = 0
    if len(runs) < 2:
        return None
    runs.sort()
    return float(runs[len(runs) // 2])


def enlarge_factor(line_height: float | None, size: tuple[int, int]) -> float:
    if not line_height or line_height >= SMALL_LINE:
        return 1.0
    factor = min(MAX_ENLARGE, TARGET_LINE / line_height)
    w, h = size
    factor = min(factor, (MAX_PIXELS / max(1, w * h)) ** 0.5)
    return factor if factor > 1.15 else 1.0


def prepare(image, ocr: dict):
    """Return a grayscale PIL image ready for OCR."""
    from PIL import Image, ImageOps
    gray = image.convert("L")
    if ocr.get("flatten_light", True):
        spread = light_spread(gray)
        if spread >= UNEVEN:
            log.info("evening out uneven light (background spread %d)", spread)
            gray = flatten_light(gray)
    if ocr.get("normalize_size", True):
        factor = enlarge_factor(text_line_height(gray), gray.size)
        if factor > 1.0:
            log.info("enlarging small text %.1f times", factor)
            gray = gray.resize((round(gray.width * factor), round(gray.height * factor)), Image.LANCZOS)
    lib = native.lib()
    rgb = gray.convert("RGB")
    w, h = rgb.size
    out_gray, _thr = lib.preprocess_image(rgb.tobytes(), w, h, 3, flags_from_config(ocr))
    out = Image.frombytes("L", (w, h), out_gray)
    if ocr.get("deskew", True):
        angle = lib.estimate_skew(out_gray, w, h)
        if abs(angle) >= 0.3:
            log.info("deskewing page by %.2f degrees", angle)
            out = out.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
    if ocr.get("pad", True):
        out = ImageOps.expand(out, border=MARGIN, fill=255)
    return out
