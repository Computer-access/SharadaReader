"""Google Cloud Vision OCR (needs the user's own API key)."""
from __future__ import annotations

import http.client
import io
import json
import logging
import urllib.error
import urllib.request

from .. import native
from .base import USER_AGENT, OcrEngine, OcrError
from .indic import google_hints

log = logging.getLogger(__name__)

ENDPOINT = "https://vision.googleapis.com/v1/images:annotate"
CONSOLE_URL = "https://console.cloud.google.com/apis/library/vision.googleapis.com"
CREDENTIALS_URL = "https://console.cloud.google.com/apis/credentials"
FEATURES = ["DOCUMENT_TEXT_DETECTION", "TEXT_DETECTION"]
MAX_SIDE = 4000


def get_api_key(config) -> str:
    stored = config["ocr"].get("google_api_key", "")
    try:
        return native.lib().unprotect(stored)
    except Exception:
        log.warning("could not decrypt Google API key")
        return ""


def set_api_key(config, key: str):
    config["ocr"]["google_api_key"] = native.lib().protect(key.strip()) if key.strip() else ""


class GoogleVisionEngine(OcrEngine):
    key = "google"
    title = "Google Cloud Vision OCR (online)"

    def wants_preprocessing(self) -> bool:
        return False

    def check(self) -> tuple[bool, str]:
        if not get_api_key(self.config):
            return False, ("No Google Cloud Vision API key. Add it in the OCR menu, OCR settings, "
                           "Google Vision.")
        return True, "API key configured (pages are sent to Google for recognition)"

    def recognize(self, image, api_key: str | None = None) -> str:
        key = api_key or get_api_key(self.config)
        if not key:
            raise OcrError("Google Cloud Vision API key is not configured.")
        img = image.convert("RGB")
        if max(img.size) > MAX_SIDE:
            img.thumbnail((MAX_SIDE, MAX_SIDE))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        hints = [h.strip() for h in self.ocr.get("google_language_hints", "").replace(";", ",")
                 .split(",") if h.strip()]
        if not hints:   # derive from the OCR languages: kan -> kn, san -> sa, ...
            hints = google_hints(self.ocr.get("languages") or [])
        feature = self.ocr.get("google_feature", "DOCUMENT_TEXT_DETECTION")
        body = {"requests": [{
            "image": {"content": native.lib().base64(buf.getvalue())},
            "features": [{"type": feature if feature in FEATURES else FEATURES[0]}],
            "imageContext": {"languageHints": hints} if hints else {},
        }]}
        req = urllib.request.Request(
            ENDPOINT, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "X-Goog-Api-Key": key})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = json.loads(exc.read().decode("utf-8"))["error"]["message"]
            except Exception:
                pass
            raise OcrError(f"Google Vision error {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise OcrError(f"Cannot reach Google Vision: {exc.reason}") from exc
        except (http.client.HTTPException, OSError) as exc:
            raise OcrError("Cannot reach Google Vision: the connection was cut off.") from exc
        res = (data.get("responses") or [{}])[0]
        if "error" in res:
            raise OcrError("Google Vision: " + res["error"].get("message", "unknown error"))
        text = (res.get("fullTextAnnotation") or {}).get("text")
        if text is None:
            ann = res.get("textAnnotations") or []
            text = ann[0].get("description", "") if ann else ""
        return text
