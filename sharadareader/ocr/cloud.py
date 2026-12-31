"""Online OCR with AI services, each with the user's own API key (stored encrypted):

- Google Gemini (Google AI Studio key): a vision language model reads the page image.
- Sarvam AI Document AI (Sarvam Vision, made in India for 22 Indian languages and English).
- Claude (Anthropic API key): Anthropic's vision model reads the page image.
- Microsoft Azure AI Vision, Read (key and endpoint of an Azure "Computer Vision" resource).

Page images are sent to the service; nothing is sent until the user adds a key and chooses
the engine.
"""
from __future__ import annotations

import gzip
import http.client
import io
import json
import logging
import re
import time
import urllib.error
import urllib.request
import uuid

from .. import native
from .base import USER_AGENT, OcrCancelled, OcrEngine, OcrError
from .indic import INDIC

log = logging.getLogger(__name__)


def get_key(config, name: str) -> str:
    stored = config["ocr"].get(name, "")
    try:
        return native.lib().unprotect(stored)
    except Exception:
        log.warning("could not decrypt %s", name)
        return ""


def set_key(config, name: str, key: str):
    config["ocr"][name] = native.lib().protect(key.strip()) if key.strip() else ""


def _png(image, max_side: int) -> bytes:
    img = image.convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


CUT_OFF = -1                                        # the connection ended before the answer
RETRY_CODES = (429, 500, 502, 503, 504, 529, CUT_OFF)   # 529: Claude is overloaded


def _http(req: urllib.request.Request, service: str, timeout: int = 120, cancel=None,
          tries: int = 4) -> bytes:
    """One request; busy or rate-limited services (429, 5xx) are asked again after a pause,
    so a long book is not left with unread pages."""
    for attempt in range(tries):
        try:
            return _http_once(req, service, timeout)
        except OcrError as exc:
            code = getattr(exc, "status", 0)
            if code not in RETRY_CODES or attempt == tries - 1:
                raise
            m = re.search(r"retry in ([\d.]+)\s*s", str(exc), re.I)
            wait = min(90.0, float(m.group(1)) + 1 if m else 5.0 * 2 ** attempt)
            log.info("%s busy (%s); trying again in %.0f s", service, code, wait)
            if cancel is not None:
                if cancel.wait(wait):
                    raise OcrCancelled("stopped")
            else:
                time.sleep(wait)
    raise OcrError(f"{service} did not answer")


def _http_once(req: urllib.request.Request, service: str, timeout: int = 120) -> bytes:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                data = gzip.decompress(data)
            return data
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
            err = body.get("error", body)
            detail = err.get("message", "") if isinstance(err, dict) else str(err)
        except Exception:
            pass
        if exc.code in (401, 403):
            detail = detail or "the API key is not valid or has no access"
        err = OcrError(f"{service} error {exc.code}: {detail or exc.reason}")
        err.status = exc.code
        raise err from exc
    except urllib.error.URLError as exc:
        raise OcrError(f"Cannot reach {service}: {exc.reason}") from exc
    except (http.client.HTTPException, OSError) as exc:     # cut off in the middle: ask again
        err = OcrError(f"Cannot reach {service}: the connection was cut off.")
        err.status = CUT_OFF
        raise err from exc


def _languages(config) -> list[str]:
    return [l for l in (config["ocr"].get("languages") or []) if l != "auto"]


# ----------------------------------------------------------------------
# Google Gemini
# ----------------------------------------------------------------------
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_URL = GEMINI_API + "/models/{model}:generateContent"
GEMINI_KEY_URL = "https://aistudio.google.com/apikey"
# Google retires Gemini models often (gemini-2.5-flash: "no longer available to new users"), so
# by default the newest Flash model the key can use is chosen from Google's own model list.
GEMINI_DEFAULT_MODEL = "automatic"
GEMINI_SKIP = ("tts", "image", "live", "audio", "embedding", "robotics", "computer-use",
               "native", "learnlm", "gemma", "aqa")
_gemini_auto: dict[str, str] = {}       # API key -> chosen model (this session)
GEMINI_PROMPT = (
    "You are an OCR engine. Transcribe all the text in this page image exactly as printed, in "
    "reading order. Keep the original language and script (for example Kannada, Sanskrit, Hindi, "
    "English) and every diacritic and conjunct. Keep line breaks of verses, a blank line between "
    "paragraphs, list markers, and table rows with cells separated by tab characters. Do not "
    "translate, correct, summarise or explain anything, and do not add any text of your own. "
    "If there is no text, answer with nothing.")


def _model_rank(name: str) -> tuple:
    """Higher is better: stable before preview/experimental, newest version, Flash before
    Flash-Lite, the plain name before dated variants."""
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
    ver = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
    unstable = any(w in name for w in ("preview", "exp", "experimental"))
    return (not unstable, ver, "lite" not in name, not re.search(r"-\d{3,}", name), -len(name))


def gemini_models(key: str) -> list[str]:
    """Gemini models this key may use for reading images (generateContent), best first."""
    names, token = [], ""
    for _ in range(10):
        url = GEMINI_API + "/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "x-goog-api-key": key})
        data = json.loads(_http(req, "Gemini", 60).decode("utf-8"))
        for m in data.get("models") or []:
            name = str(m.get("name", "")).removeprefix("models/")
            if ("generateContent" in (m.get("supportedGenerationMethods") or [])
                    and name.startswith("gemini") and not any(w in name for w in GEMINI_SKIP)):
                names.append(name)
        token = data.get("nextPageToken") or ""
        if not token:
            break
    return sorted(set(names), key=_model_rank, reverse=True)


def best_gemini_model(models: list[str]) -> str:
    flash = [m for m in models if "flash" in m]
    return (flash or models or [""])[0]


def _suggested_model(message: str) -> str:
    """Google's 404 text names the replacement: "... use models/gemini-3.8-flash ..."."""
    m = re.search(r"models/(gemini[\w.\-]*\w)", message.split("is no longer")[-1])
    return m.group(1) if m else ""


class GeminiEngine(OcrEngine):
    key = "gemini"
    title = "Google Gemini OCR (online)"

    def wants_preprocessing(self) -> bool:
        return False

    def check(self) -> tuple[bool, str]:
        if not get_key(self.config, "gemini_api_key"):
            return False, ("No Gemini API key. Add it in the OCR menu, OCR settings, Gemini.")
        model = self.ocr.get("gemini_model") or "automatic (newest Flash model)"
        return True, f"API key configured, model {model} (pages are sent to Google)"

    def _model(self, key: str) -> str:
        chosen = (self.ocr.get("gemini_model") or "").strip()
        if chosen and chosen.lower() != GEMINI_DEFAULT_MODEL:
            return chosen.removeprefix("models/")
        if key not in _gemini_auto:
            _gemini_auto[key] = best_gemini_model(gemini_models(key)) or "gemini-flash-latest"
            log.info("Gemini model chosen automatically: %s", _gemini_auto[key])
        return _gemini_auto[key]

    def recognize(self, image, api_key: str | None = None) -> str:
        key = api_key or get_key(self.config, "gemini_api_key")
        if not key:
            raise OcrError("The Gemini API key is not configured.")
        model = self._model(key)
        prompt = GEMINI_PROMPT
        langs = [INDIC[l].english for l in _languages(self.config) if l in INDIC]
        if langs:
            prompt += " The page is in " + ", ".join(langs) + "."
        body = {"contents": [{"parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png",
                                     "data": native.lib().base64(_png(image, 3072))}}]}],
                "generationConfig": {"temperature": 0}}
        try:
            data = self._generate(model, body, key)
        except OcrError as exc:
            if getattr(exc, "status", 0) != 404:
                raise
            # the model was retired: take the one Google names, else the best one available
            new = _suggested_model(str(exc))
            if not new or new == model:
                new = best_gemini_model([m for m in gemini_models(key) if m != model])
            if not new:
                raise
            log.warning("Gemini model %s is not available (%s); using %s", model, exc, new)
            _gemini_auto[key] = new
            if (self.ocr.get("gemini_model") or "").strip() == model:
                self.ocr["gemini_model"] = ""          # back to automatic
            data = self._generate(new, body, key)
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no answer")
            raise OcrError(f"Gemini gave no text ({reason}).")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        return re.sub(r"^```[a-z]*\n|\n```\s*$", "", text.strip())   # no code fences

    def _generate(self, model: str, body: dict, key: str) -> dict:
        req = urllib.request.Request(
            GEMINI_URL.format(model=model), data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "x-goog-api-key": key})
        return json.loads(_http(req, "Gemini", 180, self.cancel).decode("utf-8"))


# ----------------------------------------------------------------------
# Sarvam AI Document AI
# ----------------------------------------------------------------------
SARVAM_API = "https://api.sarvam.ai/doc-ai/v1"
SARVAM_KEY_URL = "https://dashboard.sarvam.ai"
SARVAM_TAGS = {"or": "od"}          # Sarvam writes Odia as od-IN


def sarvam_language(config) -> str:
    """BCP-47 language of the document for Sarvam ("kn-IN", "sa-IN"...); "" = let it decide."""
    for l in _languages(config):
        if l in INDIC:
            tag = INDIC[l].bcp47
            return f"{SARVAM_TAGS.get(tag, tag)}-IN"
        if l == "eng":
            return "en-IN"
    return ""


def _multipart(fields: dict, file_name: str, file_bytes: bytes, mime: str) -> tuple[bytes, str]:
    boundary = "----sharada" + uuid.uuid4().hex
    out = io.BytesIO()
    for name, value in fields.items():
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                  f"{value}\r\n".encode("utf-8"))
    out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
              f"filename=\"{file_name}\"\r\nContent-Type: {mime}\r\n\r\n".encode("utf-8"))
    out.write(file_bytes)
    out.write(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def _html_to_text(s: str) -> str:
    """Tables come back as HTML: rows as lines, cells separated by tabs."""
    if "<" not in s:
        return s
    s = re.sub(r"</t[dh]>\s*", "\t", s, flags=re.I)
    s = re.sub(r"</tr>|<br\s*/?>|</p>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    import html
    return "\n".join(l.rstrip("\t ") for l in html.unescape(s).splitlines())


class SarvamEngine(OcrEngine):
    key = "sarvam"
    title = "Sarvam AI OCR (online, Indian languages)"

    def wants_preprocessing(self) -> bool:
        return False

    def check(self) -> tuple[bool, str]:
        if not get_key(self.config, "sarvam_api_key"):
            return False, ("No Sarvam AI API key. Add it in the OCR menu, OCR settings, Sarvam AI.")
        lang = sarvam_language(self.config) or "Indian languages (automatic)"
        return True, f"API key configured, language {lang} (pages are sent to Sarvam AI)"

    def _request(self, path: str, key: str, data=None, ctype=None, method="GET"):
        headers = {"api-subscription-key": key, "User-Agent": USER_AGENT,
                   "Accept-Encoding": "gzip"}
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(SARVAM_API + path, data=data, method=method, headers=headers)
        return json.loads(_http(req, "Sarvam AI", 180, self.cancel).decode("utf-8"))

    def recognize(self, image, api_key: str | None = None) -> str:
        key = api_key or get_key(self.config, "sarvam_api_key")
        if not key:
            raise OcrError("The Sarvam AI API key is not configured.")
        fields = {"output_format": "md", "content_type": "printed"}
        lang = sarvam_language(self.config)
        if lang:
            fields["language"] = lang
        body, ctype = _multipart(fields, "page.png", _png(image, 4000), "image/png")
        job = self._request("/job/parse", key, body, ctype, "POST")
        job_id = job.get("job_id")
        if not job_id:
            raise OcrError("Sarvam AI did not start the recognition.")
        end = time.monotonic() + 300
        status = job.get("status", "pending")
        while status in ("pending", "running"):
            if self.cancel is not None and self.cancel.wait(2):
                raise OcrCancelled("stopped")
            if self.cancel is None:
                time.sleep(2)
            if time.monotonic() > end:
                raise OcrError("Sarvam AI took too long.")
            status = self._request(f"/job/{job_id}/status", key).get("status", "failed")
        if status in ("failed", "rejected"):
            raise OcrError(f"Sarvam AI could not read the page ({status}).")
        res = self._request(f"/job/{job_id}/results", key)
        blocks = []

        def collect(obj):
            if isinstance(obj, dict):
                if "text" in obj and ("reading_order" in obj or "block_id" in obj):
                    blocks.append(obj)
                    return
                for v in obj.values():
                    collect(v)
            elif isinstance(obj, list):
                for v in obj:
                    collect(v)

        collect(res)
        blocks.sort(key=lambda b: (b.get("page", b.get("page_number", 0)) or 0,
                                   b.get("reading_order", 0) or 0))
        return "\n\n".join(_html_to_text(str(b.get("text", ""))).strip() for b in blocks
                           if str(b.get("text", "")).strip())


# ----------------------------------------------------------------------
# Claude (Anthropic)
# ----------------------------------------------------------------------
CLAUDE_KEY_URL = "https://platform.claude.com/settings/keys"
CLAUDE_DEFAULT_MODEL = "claude-opus-5-5"


CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_API_VERSION = "2026-10-21"
# a page Claude declines is read again by a fallback model in the same request
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"
CLAUDE_ERRORS = {
    401: "Claude: the API key is not valid.",
    402: "Claude: there is no credit left on the account (Claude Console, Billing).",
    403: "Claude: the API key has no access to this model.",
    404: "Claude: this model does not exist or the key cannot use it.",
    429: "Claude: too many requests or no credit left; try again later.",
}


def claude_request(model: str, prompt: str, png_base64: str) -> dict:
    """The Messages API request for one page (no anthropic package needed: a plain HTTPS call,
    as for Gemini and Sarvam AI)."""
    return {
        "model": model,
        "max_tokens": 16000,
        "fallbacks": "default",                    # a declined page is retried on a fallback model
        "output_config": {"effort": "low"},        # copying text needs little thinking
        "system": prompt,
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": png_base64}},
            {"type": "text", "text": "Transcribe this page."}]}],
    }


def claude_text(answer: dict) -> str:
    """The transcription from a Messages API answer: only the text blocks, without code fences."""
    if answer.get("stop_reason") == "refusal":
        raise OcrError("Claude declined to read this page.")
    text = "".join(str(b.get("text", "")) for b in answer.get("content") or []
                   if isinstance(b, dict) and b.get("type") == "text")
    if answer.get("stop_reason") == "max_tokens":
        log.warning("Claude OCR: the page was longer than the answer limit")
    return re.sub(r"^```[a-z]*\n|\n```\s*$", "", text.strip())


class ClaudeEngine(OcrEngine):
    """Anthropic's Claude reads the page image (Messages API over HTTPS)."""
    key = "claude"
    title = "Claude OCR (online, Anthropic)"

    def wants_preprocessing(self) -> bool:
        return False

    def check(self) -> tuple[bool, str]:
        if not get_key(self.config, "claude_api_key"):
            return False, "No Claude API key. Add it in the OCR menu, OCR settings, Claude."
        return True, f"API key configured, model {self._model()} (pages are sent to Anthropic)"

    def _model(self) -> str:
        return (self.ocr.get("claude_model") or "").strip() or CLAUDE_DEFAULT_MODEL

    def recognize(self, image, api_key: str | None = None) -> str:
        key = api_key or get_key(self.config, "claude_api_key")
        if not key:
            raise OcrError("The Claude API key is not configured.")
        prompt = GEMINI_PROMPT                  # the same transcription rules as Gemini
        langs = [INDIC[l].english for l in _languages(self.config) if l in INDIC]
        if langs:
            prompt += " The page is in " + ", ".join(langs) + "."
        body = claude_request(self._model(), prompt, native.lib().base64(_png(image, 2576)))
        req = urllib.request.Request(
            CLAUDE_URL, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "x-api-key": key, "anthropic-version": CLAUDE_API_VERSION,
                     "anthropic-beta": CLAUDE_FALLBACK_BETA})
        try:
            data = _http(req, "Claude", 180, self.cancel, tries=5)
        except OcrError as exc:
            msg = CLAUDE_ERRORS.get(getattr(exc, "status", 0))
            if msg:
                raise OcrError(msg) from exc
            if str(exc).startswith("Cannot reach"):
                raise OcrError("Cannot reach Claude: check the internet connection.") from exc
            raise
        return claude_text(json.loads(data.decode("utf-8")))


# ----------------------------------------------------------------------
# Microsoft Azure AI Vision, Read (Image Analysis 4.0)
# ----------------------------------------------------------------------
# Microsoft's current "create a Foundry (Azure AI services) resource" page; its key and endpoint also
# serve Vision Read. (The older #create/Microsoft.CognitiveServicesComputerVision link now ends in the
# portal error "Invalid argument: uiDefinition".)
AZURE_KEY_URL = "https://portal.azure.com/#create/Microsoft.CognitiveServicesAIFoundry"
AZURE_API_VERSION = "2024-02-01"


def azure_read_text(result: dict) -> str:
    """readResult.blocks[].lines[].text -> lines of text, a blank line between blocks."""
    blocks = ((result or {}).get("readResult") or {}).get("blocks") or []
    return "\n\n".join("\n".join(str(l.get("text", "")) for l in b.get("lines") or [])
                       for b in blocks).strip()


class AzureVisionEngine(OcrEngine):
    key = "azure"
    title = "Microsoft Azure OCR (online)"

    def wants_preprocessing(self) -> bool:
        return False

    def _endpoint(self) -> str:
        return (self.ocr.get("azure_endpoint") or "").strip().rstrip("/")

    def check(self) -> tuple[bool, str]:
        if not get_key(self.config, "azure_api_key") or not self._endpoint():
            return False, "No Azure key or endpoint. Add them in the OCR menu, OCR settings, Azure."
        return True, "Key and endpoint configured (pages are sent to Microsoft Azure)"

    def recognize(self, image, api_key: str | None = None) -> str:
        key = api_key or get_key(self.config, "azure_api_key")
        endpoint = self._endpoint()
        if not key or not endpoint.startswith("https://"):
            raise OcrError("The Azure key or the https endpoint is not configured.")
        url = f"{endpoint}/computervision/imageanalysis:analyze?api-version={AZURE_API_VERSION}&features=read"
        req = urllib.request.Request(url, data=_png(image, 10000), method="POST", headers={
            "Ocp-Apim-Subscription-Key": key, "Content-Type": "application/octet-stream",
            "User-Agent": USER_AGENT})
        return azure_read_text(json.loads(_http(req, "Azure", 120, self.cancel).decode("utf-8")))
