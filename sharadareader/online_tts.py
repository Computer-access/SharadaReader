"""Online text-to-speech services for Save text to audio and Save as DAISY book, each with the
user's own API key (stored encrypted, like the keys of the online OCR engines):

- ElevenLabs: very natural voices; its newer models (eleven_v4, eleven_v3) read Kannada, Hindi,
  Tamil, Telugu, Malayalam, Marathi, Bengali, Gujarati and many more languages.
- Google Cloud Text-to-Speech: voices for most Indian languages (kn-IN, hi-IN, ta-IN ...).
- Microsoft Azure Speech: neural voices for most Indian languages (kn-IN-SapnaNeural ...).
- Google Gemini (AI Studio key): Gemini's speech models, free of charge on the Gemini API free tier
  (with limits per minute and per day); they find the language of the text themselves. It takes the
  same key as Gemini OCR.
- Sarvam AI Bulbul (made in India): Hindi, Kannada, Tamil, Telugu, Malayalam, Marathi, Bengali,
  Gujarati, Punjabi, Odia and Indian English. It takes the same key as Sarvam AI OCR.

Nothing is sent until the user chooses one of these synthesizers and adds a key. Every paragraph
is sent as text (long paragraphs in pieces the service accepts) and comes back as 16-bit PCM,
which is written as a WAV file, so these voices work everywhere the offline ones do (the joining,
MP3, DAISY). The key is never written to the log or into an error message.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .audiobook import AudioError, Cancelled, _auto_lang, _convert, _sentences, read_wav

log = logging.getLogger(__name__)

USER_AGENT = "SharadaReader (accessible document reader)"
RETRY_CODES = (429, 500, 502, 503, 504)


@dataclass(frozen=True)
class Provider:
    key: str            # synthesizer key (config["audio_export"]["synth"])
    title: str          # shown in the Synthesizer list
    service: str        # short name in messages
    key_url: str        # where a key is made (opened in the browser)
    info: str           # shown on the Voice tab when the service is chosen
    max_chars: int      # longest text sent in one request
    has_model: bool = False
    default_model: str = ""
    has_region: bool = False
    static_voices: bool = False     # the voices are known without asking the service


PROVIDERS = {
    "elevenlabs": Provider(
        "elevenlabs", "ElevenLabs (online)", "ElevenLabs",
        "https://elevenlabs.io/app/api/api-keys",
        "ElevenLabs reads with very natural voices; the model eleven_v4 also reads Kannada, Hindi and "
        "other Indian languages. Needs an ElevenLabs API key (ElevenLabs charges for the characters "
        "read). The text is sent to ElevenLabs. The key is stored encrypted.",
        4000, has_model=True, default_model="eleven_v4"),
    "google_tts": Provider(
        "google_tts", "Google Cloud Text-to-Speech (online)", "Google Cloud Text-to-Speech",
        "https://console.cloud.google.com/apis/library/texttospeech.googleapis.com",
        "Google Cloud Text-to-Speech has voices for Kannada, Hindi, Tamil, Telugu, Malayalam, Marathi, "
        "Bengali, Gujarati and many more languages. Needs a Google Cloud API key with the "
        "Text-to-Speech API turned on (Google charges for the characters read). The text is sent to "
        "Google. The key is stored encrypted.",
        1500),
    "azure_tts": Provider(
        "azure_tts", "Microsoft Azure Speech (online)", "Microsoft Azure Speech",
        "https://portal.azure.com/#create/Microsoft.CognitiveServicesSpeechServices",
        "Microsoft Azure Speech has neural voices for Kannada, Hindi, Tamil, Telugu, Malayalam, "
        "Marathi, Bengali, Gujarati and many more languages. Needs a Speech resource in the Azure "
        "portal: Keys and Endpoint lists KEY 1 and the Location/Region (for example centralindia). "
        "The text is sent to Microsoft. The key is stored encrypted.",
        3000, has_region=True),
    "gemini_tts": Provider(
        "gemini_tts", "Google Gemini voices, AI Studio (online, free tier)", "Google Gemini",
        "https://aistudio.google.com/apikey",
        "Google Gemini reads with natural voices and finds the language by itself: Kannada, Hindi, "
        "Tamil, Telugu, Malayalam, Marathi, Bengali, Gujarati and many more. Needs a Gemini API key "
        "from Google AI Studio; the key of Gemini OCR is used when this one is empty. Its free tier "
        "costs nothing but allows only some requests a minute and a day, and Google may use what is "
        "sent on the free tier to improve its products. Speech rate and pitch are not used by this "
        "service. The text is sent to Google. The key is stored encrypted.",
        1500, has_model=True, default_model="gemini-3.8-flash-tts", static_voices=True),
    "sarvam_tts": Provider(
        "sarvam_tts", "Sarvam AI Bulbul (online, Indian languages)", "Sarvam AI",
        "https://dashboard.sarvam.ai/",
        "Sarvam AI (India) reads Hindi, Kannada, Tamil, Telugu, Malayalam, Marathi, Bengali, "
        "Gujarati, Punjabi, Odia and Indian English with its Bulbul voices. Needs a Sarvam AI API key; "
        "the key of Sarvam AI OCR is used when this one is empty. The text is sent to Sarvam AI. The "
        "key is stored encrypted.",
        1500, has_model=True, default_model="bulbul:v3", static_voices=True),
}

# Indian language tag -> the locale the services use
_LOCALES = {"kn": "kn-IN", "hi": "hi-IN", "ta": "ta-IN", "te": "te-IN", "ml": "ml-IN", "mr": "mr-IN",
            "bn": "bn-IN", "gu": "gu-IN", "pa": "pa-IN", "or": "or-IN", "sa": "hi-IN", "ne": "ne-NP",
            "si": "si-LK", "ur": "ur-IN", "as": "as-IN", "en": "en-IN"}
SARVAM_LANGS = {"hi-IN", "bn-IN", "ta-IN", "te-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "pa-IN",
                "od-IN", "en-IN"}
SARVAM_SPEAKERS = ["shubh", "aditya", "ritu", "priya", "neha", "rahul", "pooja", "rohan", "simran",
                   "kavya", "amit", "dev", "ishita", "shreya", "ratan", "varun", "manan", "sumit",
                   "roopa", "kabir", "aayan", "ashutosh", "advait", "anand", "tanya", "tarun", "sunny",
                   "mani", "gokul", "vijay", "shruti", "suhani", "mohit", "kavitha", "rehan", "soham",
                   "rupali"]                               # the voices of bulbul:v3


# the key of an online OCR engine of the same company, used when the voice has no key of its own
OCR_KEYS = {"sarvam_tts": "sarvam_api_key", "gemini_tts": "gemini_api_key"}
GEMINI_VOICES = ["Kore", "Zephyr", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe",
                 "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib",
                 "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima",
                 "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat"]


class OnlineTtsError(AudioError):
    pass


def is_online(synth: str) -> bool:
    return synth in PROVIDERS


# ----------------------------------------------------------------------
# keys (encrypted with the C core, as the OCR keys)
# ----------------------------------------------------------------------
def _lib():
    from . import native
    return native.lib()


def protect(plain: str) -> str:
    plain = (plain or "").strip()
    return _lib().protect(plain) if plain else ""


def unprotect(stored: str) -> str:
    if not stored:
        return ""
    try:
        return _lib().unprotect(stored)
    except Exception:  # noqa: BLE001 - a key from another Windows account cannot be read
        log.warning("could not decrypt an online voice key")
        return ""


def get_key(config, provider: str) -> str:
    """The plain key of a service ("" when none). Sarvam AI falls back to the OCR key."""
    stored = (config["audio_export"].get("online_keys") or {}).get(provider, "")
    key = unprotect(stored)
    fallback = OCR_KEYS.get(provider)
    if not key and fallback:
        key = unprotect(config["ocr"].get(fallback, ""))
    return key


def set_key(config, provider: str, key: str):
    keys = dict(config["audio_export"].get("online_keys") or {})
    keys[provider] = protect(key)
    config["audio_export"]["online_keys"] = keys


def speech_settings(config, provider: str) -> dict:
    """What a synthesizer of this service needs besides the voice (the key stays encrypted)."""
    a = config["audio_export"]
    stored = (a.get("online_keys") or {}).get(provider, "")
    if not stored and OCR_KEYS.get(provider):
        stored = config["ocr"].get(OCR_KEYS[provider], "")
    return {"api_key": stored, "region": (a.get("azure_tts_region") or "").strip(),
            "model": ((a.get("online_models") or {}).get(provider) or "").strip()}


def _plain_key(speech_cfg: dict, p: Provider) -> str:
    key = unprotect(speech_cfg.get("api_key", ""))
    if not key:
        raise OnlineTtsError(f"No API key for {p.service}. Add it on the Voice tab: choose "
                             f"{p.service} as the synthesizer and type the key in API key.")
    return key


# ----------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------
def _message(raw: bytes) -> str:
    """The service's own error text (all four answer with JSON in their own shape)."""
    try:
        body = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return raw.decode("utf-8", "replace").strip()[:200]
    for name in ("error", "detail"):
        err = body.get(name) if isinstance(body, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err.get("msg") or err.get("status") or "")[:300]
        if isinstance(err, list) and err and isinstance(err[0], dict):
            return str(err[0].get("msg") or err[0].get("message") or "")[:300]
        if isinstance(err, str):
            return err[:300]
    return ""


def _wait_seconds(exc: urllib.error.HTTPError, detail: str, attempt: int) -> float:
    """How long to wait before asking again: the service's Retry-After or "retry in 23.5s" when it
    says so (the free tier of Gemini does), otherwise 5, 10, 20 ... seconds; at most 90."""
    try:
        after = float((exc.headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        after = 0.0
    m = re.search(r"retry in ([\d.]+)\s*s", detail, re.I)
    if m:
        after = max(after, float(m.group(1)) + 1)
    return min(90.0, after or 5.0 * 2 ** attempt)


def _daily_limit(detail: str) -> bool:
    """A quota for the day (asking again today does not help)."""
    return bool(re.search(r"per[ _]?day|daily", detail, re.I))


def _http(req: urllib.request.Request, service: str, timeout: int = 120, cancel=None,
          tries: int = 6) -> tuple[bytes, dict]:
    """(body, headers) of one request; a busy service (429, 5xx) is asked again after a pause."""
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), dict(resp.headers or {})
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read() or b""
                detail = _message(raw)
            except Exception:  # noqa: BLE001
                raw, detail = b"", ""
            daily = exc.code == 429 and _daily_limit(raw.decode("utf-8", "replace"))   # Gemini: a quotaId ...PerDay...
            if exc.code in RETRY_CODES and attempt < tries - 1 and not daily:
                wait = _wait_seconds(exc, detail, attempt)
                log.info("%s busy (%s); trying again in %.0f s", service, exc.code, wait)
                if cancel is not None:
                    if cancel.wait(wait):
                        raise Cancelled("stopped") from exc
                else:
                    time.sleep(wait)
                continue
            if exc.code in (401, 403):
                detail = detail or "the API key is not valid or has no access"
            elif exc.code == 429:
                detail = detail or "too many requests, or the account has no characters left"
                if daily:
                    detail += " (the limit for today is used up; the finished files are kept)"
            raise OnlineTtsError(f"{service} error {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise OnlineTtsError(f"Cannot reach {service}: {exc.reason}. Check the internet "
                                 f"connection.") from exc
        except TimeoutError as exc:
            raise OnlineTtsError(f"{service} did not answer in time.") from exc
    raise OnlineTtsError(f"{service} did not answer")


def _json_request(url: str, body: Optional[dict], headers: dict, method: str = "POST") -> urllib.request.Request:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    h = {"User-Agent": USER_AGENT, **headers}
    if data is not None:
        h["Content-Type"] = "application/json"
    return urllib.request.Request(url, data=data, method=method, headers=h)


# ----------------------------------------------------------------------
# audio
# ----------------------------------------------------------------------
def pcm_of(data: bytes, raw_rate: int = 24000) -> tuple[tuple[int, int, int], bytes]:
    """((rate, bytes a sample, channels), frames) of what a service sent: a WAV file, or raw
    16-bit mono PCM at raw_rate."""
    if data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data), "rb") as r:
                return (r.getframerate(), r.getsampwidth(), r.getnchannels()), r.readframes(r.getnframes())
        except (wave.Error, EOFError):
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "piece.wav"
                p.write_bytes(data)
                return read_wav(p)
    return (raw_rate, 2, 1), data[: len(data) - len(data) % 2]


def write_pieces(pieces: list[tuple[tuple[int, int, int], bytes]], path: Path):
    """The pieces of one paragraph as one WAV file (in the first piece's format)."""
    if not pieces:
        raise OnlineTtsError("The service sent no audio.")
    fmt = pieces[0][0]
    with wave.open(str(path), "wb") as w:
        w.setframerate(fmt[0])
        w.setsampwidth(fmt[1])
        w.setnchannels(fmt[2])
        for f, frames in pieces:
            w.writeframes(frames if f == fmt else _convert(frames, *f, *fmt))


def split_text(text: str, n: int) -> list[str]:
    return _sentences(text, n)


def _lang_of(text: str) -> tuple[str, str]:
    """(service locale, English name of the language) of the text's script."""
    tag, english = _auto_lang(text)
    return _LOCALES.get(tag, "en-IN"), english


def _rate(speech_cfg: dict) -> int:
    try:
        return max(-10, min(10, int(speech_cfg.get("rate") or 0)))
    except (TypeError, ValueError):
        return 0


def _pitch(speech_cfg: dict) -> int:
    try:
        return max(-10, min(10, int(speech_cfg.get("pitch") or 0)))
    except (TypeError, ValueError):
        return 0


def _volume(speech_cfg: dict) -> int:
    v = speech_cfg.get("volume")
    try:
        return max(0, min(100, int(100 if v is None else v)))
    except (TypeError, ValueError):
        return 100


def rate_factor(rate: int) -> float:
    """-10..10 as a speed factor: 0.5 (slowest) .. 1.0 (normal) .. 3.0 (fastest)."""
    return 1.0 + rate * (0.2 if rate > 0 else 0.05)


# ----------------------------------------------------------------------
# the synthesizers (the same methods as audiobook.SapiSynth)
# ----------------------------------------------------------------------
@dataclass
class OnlineVoice:
    id: str
    name: str
    lang: str = ""


class _OnlineSynth:
    provider = ""

    def __init__(self, speech_cfg: dict, cancel=None):
        self.p = PROVIDERS[self.provider]
        self.cfg = speech_cfg
        self.key = _plain_key(speech_cfg, self.p)
        self.fixed = (speech_cfg.get("voice") or "").strip()
        self.model = (speech_cfg.get("model") or "").strip() or self.p.default_model
        self.rate, self.pitch, self.volume = _rate(speech_cfg), _pitch(speech_cfg), _volume(speech_cfg)
        self.cancel = cancel
        self.missing: set[str] = set()
        self.locale, self.current = "en-IN", self.fixed

    @property
    def name(self) -> str:
        return f"{self.p.service} {self.fixed}".strip()

    def for_text(self, text: str):
        self.locale, english = _lang_of(text)
        if not self.fixed:
            self.current = self._voice_for(self.locale, english)

    def _voice_for(self, locale: str, english: str) -> str:
        return ""

    def to_wav(self, text: str, path: Path):
        pieces = [self._speak(chunk) for chunk in split_text(text, self.p.max_chars) if chunk.strip()]
        write_pieces(pieces, Path(path))

    def _speak(self, text: str) -> tuple[tuple[int, int, int], bytes]:
        raise NotImplementedError

    def close(self):
        pass


class ElevenLabsSynth(_OnlineSynth):
    provider = "elevenlabs"
    API = "https://api.elevenlabs.io"

    def __init__(self, speech_cfg: dict, cancel=None):
        super().__init__(speech_cfg, cancel)
        if not self.fixed:
            voices = elevenlabs_voices(self.key)
            if not voices:
                raise OnlineTtsError("This ElevenLabs account has no voices. Add one in ElevenLabs, "
                                     "My Voices, or choose a voice in the Voice list.")
            self.fixed = voices[0].id
            self._shown = voices[0].name
        self.current = self.fixed

    @property
    def name(self) -> str:
        return "ElevenLabs " + getattr(self, "_shown", self.fixed)

    def _speak(self, text):
        # wav_22050: a WAV file (16-bit mono); 44.1 kHz would need a Pro plan
        url = (f"{self.API}/v1/text-to-speech/{urllib.parse.quote(self.current, safe='')}"
               f"?output_format=wav_22050")
        body = {"text": text, "model_id": self.model}
        if self.rate:                               # otherwise the voice keeps its own settings
            body["voice_settings"] = {"speed": round(max(0.7, min(1.2, 1.0 + self.rate * 0.02)), 2)}
        lang = self.locale.split("-")[0]
        if lang != "en" and not self.model.startswith("eleven_multilingual"):
            body["language_code"] = lang            # ignored by the models that do not take it
        data, _h = _http(_json_request(url, body, {"xi-api-key": self.key}), "ElevenLabs",
                         cancel=self.cancel)
        return pcm_of(data, 22050)


def elevenlabs_voices(key: str) -> list[OnlineVoice]:
    out, token = [], ""
    for _ in range(20):
        url = ElevenLabsSynth.API + "/v2/voices?page_size=100" + (
            f"&next_page_token={urllib.parse.quote(token)}" if token else "")
        data, _h = _http(_json_request(url, None, {"xi-api-key": key}, "GET"), "ElevenLabs", 60)
        body = json.loads(data.decode("utf-8"))
        for v in body.get("voices") or []:
            labels = v.get("labels") or {}
            extra = ", ".join(str(labels[k]) for k in ("gender", "accent", "language") if labels.get(k))
            name = str(v.get("name") or v.get("voice_id"))
            out.append(OnlineVoice(str(v.get("voice_id")), f"{name} ({extra})" if extra else name,
                                   str(labels.get("language") or "")))
        token = body.get("next_page_token") or ""
        if not body.get("has_more") or not token:
            break
    return out


class GoogleTtsSynth(_OnlineSynth):
    provider = "google_tts"
    API = "https://texttospeech.googleapis.com/v1"
    RATE = 22050

    def _voice_for(self, locale, english):
        return ""                                   # Google picks its voice for the language

    def _speak(self, text):
        voice = {"languageCode": self.locale}
        if self.current:
            voice["name"] = self.current
            voice["languageCode"] = "-".join(self.current.split("-")[:2])
        audio = {"audioEncoding": "LINEAR16", "sampleRateHertz": self.RATE,
                 "speakingRate": round(max(0.25, min(4.0, rate_factor(self.rate))), 2)}
        if self.pitch:
            audio["pitch"] = float(self.pitch * 2)             # semitones
        if self.volume < 100:
            audio["volumeGainDb"] = round(max(-96.0, 20 * math.log10(max(self.volume, 1) / 100)), 1)
        body = {"input": {"text": text}, "voice": voice, "audioConfig": audio}
        data, _h = _http(_json_request(self.API + "/text:synthesize", body, {"X-Goog-Api-Key": self.key}),
                         "Google Cloud Text-to-Speech", cancel=self.cancel)
        content = json.loads(data.decode("utf-8")).get("audioContent") or ""
        if not content:
            raise OnlineTtsError("Google Cloud Text-to-Speech sent no audio.")
        return pcm_of(base64.b64decode(content), self.RATE)


def google_voices(key: str) -> list[OnlineVoice]:
    data, _h = _http(_json_request(GoogleTtsSynth.API + "/voices", None, {"X-Goog-Api-Key": key}, "GET"),
                     "Google Cloud Text-to-Speech", 60)
    out = []
    for v in json.loads(data.decode("utf-8")).get("voices") or []:
        name = str(v.get("name") or "")
        langs = v.get("languageCodes") or []
        if not name:
            continue
        gender = str(v.get("ssmlGender") or "").lower().replace("_", " ")
        out.append(OnlineVoice(name, f"{name} ({gender})" if gender and gender != "ssml voice gender unspecified"
                               else name, str(langs[0]) if langs else ""))
    return _indian_first(out)


class AzureTtsSynth(_OnlineSynth):
    provider = "azure_tts"
    RATE = 24000

    def __init__(self, speech_cfg: dict, cancel=None):
        super().__init__(speech_cfg, cancel)
        self.base = azure_base(speech_cfg.get("region", ""))
        self._voices: Optional[list[OnlineVoice]] = None

    def _voice_for(self, locale, english):
        if self._voices is None:
            self._voices = azure_voices(self.key, self.cfg.get("region", ""))
        match = [v for v in self._voices if v.lang.lower() == locale.lower()]
        if not match and locale.endswith("-IN") and locale != "en-IN":
            self.missing.add(english)
        match = match or [v for v in self._voices if v.lang.lower() == "en-in"] or self._voices
        if not match:
            raise OnlineTtsError("Microsoft Azure Speech listed no voices.")
        return match[0].id

    def _speak(self, text):
        from xml.sax.saxutils import escape, quoteattr
        voice = self.current or self._voice_for(self.locale, "")
        lang = "-".join(voice.split("-")[:2])
        pct = round((rate_factor(self.rate) - 1) * 100)
        prosody = f' rate="{pct:+d}%"' if pct else ""
        if self.pitch:
            prosody += f' pitch="{self.pitch * 5:+d}%"'
        if self.volume < 100:
            prosody += f' volume="{self.volume}"'
        body = escape(text)
        if prosody:
            body = f"<prosody{prosody}>{body}</prosody>"
        ssml = (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang={quoteattr(lang)}>"
                f"<voice name={quoteattr(voice)}>{body}</voice></speak>")
        req = urllib.request.Request(self.base["speak"], data=ssml.encode("utf-8"), method="POST", headers={
            "Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm", "User-Agent": USER_AGENT})
        data, _h = _http(req, "Microsoft Azure Speech", cancel=self.cancel)
        return pcm_of(data, self.RATE)


def azure_base(region: str) -> dict:
    """The addresses of a region name (centralindia) or of a resource endpoint (https://...)."""
    region = (region or "").strip().rstrip("/")
    if not region:
        raise OnlineTtsError("Type the region of the Azure Speech resource (for example centralindia) "
                             "on the Voice tab.")
    if region.lower().startswith("https://"):
        return {"speak": region + "/cognitiveservices/v1",
                "voices": region + "/tts/cognitiveservices/voices/list"}
    if not re.fullmatch(r"[A-Za-z0-9]+", region):
        raise OnlineTtsError("The Azure region is a name such as centralindia, or an https:// endpoint.")
    host = f"https://{region.lower()}.tts.speech.microsoft.com/cognitiveservices"
    return {"speak": host + "/v1", "voices": host + "/voices/list"}


def azure_voices(key: str, region: str) -> list[OnlineVoice]:
    req = urllib.request.Request(azure_base(region)["voices"], method="GET", headers={
        "Ocp-Apim-Subscription-Key": key, "User-Agent": USER_AGENT})
    data, _h = _http(req, "Microsoft Azure Speech", 60)
    out = []
    for v in json.loads(data.decode("utf-8")) or []:
        short = str(v.get("ShortName") or "")
        if not short:
            continue
        shown = v.get("LocalName") or v.get("DisplayName") or short
        out.append(OnlineVoice(short, f"{shown} - {v.get('LocaleName') or v.get('Locale', '')}, "
                                      f"{str(v.get('Gender') or '').lower()} ({short})", str(v.get("Locale") or "")))
    return _indian_first(out)


class SarvamTtsSynth(_OnlineSynth):
    provider = "sarvam_tts"
    API = "https://api.sarvam.ai/text-to-speech"
    RATE = 22050

    def for_text(self, text: str):
        self.locale, english = _lang_of(text)
        if self.locale == "or-IN":
            self.locale = "od-IN"                  # Sarvam's tag for Odia
        if self.locale not in SARVAM_LANGS:
            self.missing.add(english)
            self.locale = "hi-IN" if self.locale in ("ne-NP",) else "en-IN"

    def _speak(self, text):
        body = {"text": text, "language_code": self.locale, "target_language_code": self.locale,
                "model": self.model, "speech_sample_rate": self.RATE, "output_audio_codec": "wav",
                "pace": round(max(0.5, min(2.0, rate_factor(self.rate))), 2),
                "loudness": round(max(0.1, min(2.5, self.volume / 100)), 2)}
        if self.fixed:
            body["speaker"] = self.fixed
        if self.pitch:
            body["pitch"] = round(self.pitch * 0.05, 2)
        data, _h = _http(_json_request(self.API, body, {"api-subscription-key": self.key}), "Sarvam AI",
                         cancel=self.cancel)
        audios = json.loads(data.decode("utf-8")).get("audios") or []
        if not audios:
            raise OnlineTtsError("Sarvam AI sent no audio.")
        pieces = [pcm_of(base64.b64decode(a), self.RATE) for a in audios]
        fmt = pieces[0][0]
        return fmt, b"".join(f if pf == fmt else _convert(f, *pf, *fmt) for pf, f in pieces)


class GeminiTtsSynth(_OnlineSynth):
    """Gemini's speech models (generateContent with audio out). They find the language of the text
    themselves; the answer is a WAV file or raw 16-bit PCM at 24 kHz."""
    provider = "gemini_tts"
    API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    RATE = 24000

    @property
    def name(self) -> str:
        return f"Google Gemini {self.fixed or GEMINI_VOICES[0]}"

    def for_text(self, text: str):
        pass                                        # the model finds the language itself

    def _speak(self, text):
        url = self.API.format(model=urllib.parse.quote(self.model, safe=".-_"))
        body = {"contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.fixed or GEMINI_VOICES[0]}}}}}
        data, _h = _http(_json_request(url, body, {"x-goog-api-key": self.key}), "Google Gemini",
                         cancel=self.cancel)
        answer = json.loads(data.decode("utf-8"))
        for cand in answer.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data") or {}
                if inline.get("data"):
                    rate = self.RATE
                    m = re.search(r"rate=(\d+)", str(inline.get("mimeType") or inline.get("mime_type") or ""))
                    if m:
                        rate = int(m.group(1))
                    return pcm_of(base64.b64decode(inline["data"]), rate)
        why = ((answer.get("promptFeedback") or {}).get("blockReason")
               or next((c.get("finishReason") for c in answer.get("candidates") or [] if c.get("finishReason")), ""))
        raise OnlineTtsError("Google Gemini sent no audio" + (f" ({why})." if why else ".")
                             + " Check that the model is a speech (TTS) model.")


def gemini_voices(key: str = "") -> list[OnlineVoice]:
    return [OnlineVoice(v, v) for v in GEMINI_VOICES]


def sarvam_voices(key: str = "") -> list[OnlineVoice]:
    return [OnlineVoice(s, s.capitalize()) for s in SARVAM_SPEAKERS]


def _indian_first(voices: list[OnlineVoice]) -> list[OnlineVoice]:
    return sorted(voices, key=lambda v: (not v.lang.endswith("-IN"), v.lang, v.name.lower()))


SYNTH_CLASSES = {"elevenlabs": ElevenLabsSynth, "google_tts": GoogleTtsSynth, "azure_tts": AzureTtsSynth,
                 "gemini_tts": GeminiTtsSynth, "sarvam_tts": SarvamTtsSynth}


def make_synth(speech_cfg: dict, cancel=None):
    return SYNTH_CLASSES[speech_cfg["synth"]](speech_cfg, cancel)


def list_voices(provider: str, key: str, region: str = "") -> list[OnlineVoice]:
    """The voices of a service for this key (asks the service; raises OnlineTtsError)."""
    if provider == "sarvam_tts":
        return sarvam_voices(key)
    if provider == "gemini_tts":
        return gemini_voices(key)
    if not key:
        raise OnlineTtsError(f"Type the {PROVIDERS[provider].service} API key first.")
    if provider == "elevenlabs":
        return elevenlabs_voices(key)
    if provider == "google_tts":
        return google_voices(key)
    if provider == "azure_tts":
        return azure_voices(key, region)
    return []
