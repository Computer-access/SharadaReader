"""Online voices (ElevenLabs, Google Cloud, Microsoft Azure, Sarvam AI) without a network:
urllib.request.urlopen is replaced by a fake server, so no paid request is ever made."""
import base64
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="sharada_online_tts_"))
os.environ.setdefault("SHARADA_HOME", str(TMP / "home"))

from sharadareader import audiobook as ab  # noqa: E402
from sharadareader import online_tts as ot  # noqa: E402
from sharadareader.config import Config  # noqa: E402
from sharadareader.document import HEADING, PARAGRAPH, Block  # noqa: E402

KANNADA = "ಕನ್ನಡ ಪುಸ್ತಕವನ್ನು ಓದುತ್ತಿದ್ದೇನೆ."


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def wav_bytes(seconds=0.1, rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\1\0" * int(rate * seconds))
    return buf.getvalue()


class Resp(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class OnlineTtsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(TMP / "online_tts.json")
        self.calls = []
        self.replies = []
        old = urllib.request.urlopen
        urllib.request.urlopen = self._urlopen
        self.addCleanup(setattr, urllib.request, "urlopen", old)

    def _urlopen(self, req, timeout=0):
        self.calls.append(req)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, (dict, list)):
            reply = json.dumps(reply).encode("utf-8")
        return Resp(reply)

    def _speech(self, synth, key="secret-key-123", **more):
        ot.set_key(self.cfg, synth, key)
        return {"synth": synth, "voice": "", "rate": 0, "volume": 100, "pitch": 0,
                **ot.speech_settings(self.cfg, synth), **more}

    def _body(self, req):
        return json.loads(req.data.decode("utf-8"))

    def test_offered_and_keys_encrypted(self):
        for k in ot.PROVIDERS:
            self.assertIn(k, ab.available_synths({}))
            self.assertIn(k, ab.SYNTHS)
        ot.set_key(self.cfg, "elevenlabs", "  abc123  ")
        stored = self.cfg["audio_export"]["online_keys"]["elevenlabs"]
        self.assertTrue(stored)
        self.assertEqual(ot.get_key(self.cfg, "elevenlabs"), "abc123")
        ot.set_key(self.cfg, "elevenlabs", "")
        self.assertEqual(ot.get_key(self.cfg, "elevenlabs"), "")
        from sharadareader.ocr import cloud
        cloud.set_key(self.cfg, "sarvam_api_key", "ocr-key")
        self.assertEqual(ot.get_key(self.cfg, "sarvam_tts"), "ocr-key", "Sarvam TTS takes the OCR key")

    def test_missing_key(self):
        sp = {"synth": "google_tts", "api_key": ""}
        with self.assertRaises(ab.AudioError) as ctx:
            ab.make_synth(sp)
        self.assertIn("API key", str(ctx.exception))
        self.assertEqual(self.calls, [], "nothing is sent without a key")

    def test_elevenlabs(self):
        self.replies = [{"voices": [{"voice_id": "v1", "name": "Asha", "labels": {"gender": "female"}}],
                         "has_more": False}, wav_bytes()]
        synth = ab.make_synth(self._speech("elevenlabs", rate=5))
        self.assertEqual(synth.name, "ElevenLabs Asha (female)")
        out = TMP / "el.wav"
        synth.for_text(KANNADA)
        synth.to_wav(KANNADA, out)
        voices_req, speak = self.calls
        self.assertIn("/v2/voices", voices_req.full_url)
        self.assertEqual(speak.get_header("Xi-api-key"), "secret-key-123")
        self.assertTrue(speak.full_url.startswith("https://api.elevenlabs.io/v1/text-to-speech/v1?"))
        self.assertIn("output_format=wav_22050", speak.full_url)
        body = self._body(speak)
        self.assertEqual((body["text"], body["model_id"], body["language_code"]), (KANNADA, "eleven_v4", "kn"))
        self.assertAlmostEqual(body["voice_settings"]["speed"], 1.1)
        with wave.open(str(out)) as w:
            self.assertEqual((w.getframerate(), w.getsampwidth()), (22050, 2))

    def test_google_long_text_in_pieces(self):
        pcm = b"\2\0" * 2205
        self.replies = [{"audioContent": base64.b64encode(wav_bytes()).decode()},
                        {"audioContent": base64.b64encode(pcm).decode()}]   # raw PCM is taken too
        synth = ab.make_synth(self._speech("google_tts", volume=50, pitch=2))
        text = ("ಇದು ಒಂದು ವಾಕ್ಯ. " * 120).strip()                           # longer than one request
        out = TMP / "g.wav"
        synth.for_text(text)
        synth.to_wav(text, out)
        self.assertEqual(len(self.calls), 2)
        req = self.calls[0]
        self.assertEqual(req.full_url, "https://texttospeech.googleapis.com/v1/text:synthesize")
        self.assertEqual(req.get_header("X-goog-api-key"), "secret-key-123")
        body = self._body(req)
        self.assertEqual(body["voice"], {"languageCode": "kn-IN"})
        self.assertEqual(body["audioConfig"]["audioEncoding"], "LINEAR16")
        self.assertEqual(body["audioConfig"]["pitch"], 4.0)
        self.assertLess(body["audioConfig"]["volumeGainDb"], 0)
        self.assertTrue(all(len(self._body(c)["input"]["text"]) <= 1500 for c in self.calls))
        with wave.open(str(out)) as w:
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), 0.2, places=2)

    def test_azure(self):
        voices = [{"ShortName": "en-IN-NeerjaNeural", "Locale": "en-IN", "LocalName": "Neerja", "Gender": "Female"},
                  {"ShortName": "kn-IN-SapnaNeural", "Locale": "kn-IN", "LocalName": "ಸಪ್ನಾ", "Gender": "Female"}]
        self.replies = [voices, b"\0\0" * 2400]
        synth = ab.make_synth(self._speech("azure_tts", region="centralindia"))
        synth.for_text(KANNADA + " <b>&")
        synth.to_wav(KANNADA + " <b>&", TMP / "az.wav")
        listing, speak = self.calls
        self.assertEqual(listing.full_url,
                         "https://centralindia.tts.speech.microsoft.com/cognitiveservices/voices/list")
        self.assertEqual(speak.full_url, "https://centralindia.tts.speech.microsoft.com/cognitiveservices/v1")
        self.assertEqual(speak.get_header("X-microsoft-outputformat"), "raw-24khz-16bit-mono-pcm")
        ssml = speak.data.decode("utf-8")
        self.assertIn('name="kn-IN-SapnaNeural"', ssml)
        self.assertIn("&lt;b&gt;&amp;", ssml, "the text is escaped in the SSML")
        with wave.open(str(TMP / "az.wav")) as w:
            self.assertEqual(w.getframerate(), 24000)
        with self.assertRaises(ab.AudioError):
            ab.make_synth(self._speech("azure_tts", region="bad region/x"))

    def test_sarvam_and_unsupported_language(self):
        self.replies = [{"request_id": "r", "audios": [base64.b64encode(wav_bytes()).decode()]}]
        synth = ab.make_synth(self._speech("sarvam_tts", voice="kavya"))
        synth.for_text(KANNADA)
        synth.to_wav(KANNADA, TMP / "sv.wav")
        req = self.calls[0]
        self.assertEqual(req.full_url, "https://api.sarvam.ai/text-to-speech")
        self.assertEqual(req.get_header("Api-subscription-key"), "secret-key-123")
        body = self._body(req)
        self.assertEqual((body["language_code"], body["speaker"], body["model"]), ("kn-IN", "kavya", "bulbul:v3"))
        synth.for_text("සිංහල")                                          # Sinhala: not offered by Sarvam
        self.assertIn("Sinhala", synth.missing)

    def test_errors_do_not_show_the_key(self):
        err = urllib.error.HTTPError("https://x", 401, "Unauthorized", {},
                                     io.BytesIO(b'{"detail": {"status": "invalid_api_key", '
                                                b'"message": "Invalid API key"}}'))
        self.replies = [err]
        synth = ab.make_synth(self._speech("elevenlabs", voice="v1"))
        with self.assertRaises(ab.AudioError) as ctx:
            synth.to_wav("Hello.", TMP / "e.wav")
        self.assertIn("ElevenLabs error 401: Invalid API key", str(ctx.exception))
        self.assertNotIn("secret-key-123", str(ctx.exception))
        self.replies = [urllib.error.URLError("no network")]
        with self.assertRaises(ab.AudioError) as ctx:
            synth.to_wav("Hello.", TMP / "e.wav")
        self.assertIn("Cannot reach ElevenLabs", str(ctx.exception))

    def test_daisy_with_an_online_voice(self):
        pages = [[Block(HEADING, "One", 1), Block(PARAGRAPH, "First."), Block(PARAGRAPH, KANNADA)]]
        self.replies = [{"audioContent": base64.b64encode(wav_bytes()).decode()} for _ in range(3)]
        folder = TMP / "daisy_online"
        ab.export_daisy(pages, str(folder), "Book", self._speech("google_tts"), "kn")
        self.assertTrue((folder / "ncc.html").exists())
        self.assertEqual(len(self.calls), 3)


if __name__ == "__main__":
    unittest.main()
