"""Prepare page images for OCR using the C core (gray, contrast, denoise, deskew)."""
from __future__ import annotations

import logging

from .. import native

log = logging.getLogger(__name__)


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


def prepare(image, ocr: dict):
    """Return a grayscale PIL image ready for OCR."""
    from PIL import Image
    lib = native.lib()
    rgb = image.convert("RGB")
    w, h = rgb.size
    gray, _thr = lib.preprocess_image(rgb.tobytes(), w, h, 3, flags_from_config(ocr))
    out = Image.frombytes("L", (w, h), gray)
    if ocr.get("deskew", True):
        angle = lib.estimate_skew(gray, w, h)
        if abs(angle) >= 0.3:
            log.info("deskewing page by %.2f degrees", angle)
            out = out.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
    return out
