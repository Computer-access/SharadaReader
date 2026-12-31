"""Online voices (IBM Watson, Google, Microsoft Azure, Sarvam AI, ElevenLabs) without a network:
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
from unittest import mock
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="sharada_online_tts_"))
os.environ.setdefault("SHARADA_HOME", str(TMP / "home"))
os.environ.setdefault("SHARADA_LOCAL_DATA", str(TMP / "local"))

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

    def test_connection_cut_off(self):
        """A connection that ends in the middle is asked again; if it stays so, plain words say it."""
        import http.client
        import urllib.request
        from sharadareader.ocr import cloud
        req = urllib.request.Request("https://example.invalid/")
        with mock.patch("time.sleep"):
            self.replies = [http.client.RemoteDisconnected("closed"), ConnectionResetError("reset"), b"ok"]
            self.assertEqual(ot._http(req, "Voices")[0], b"ok")
            self.replies = [http.client.IncompleteRead(b"") for _ in range(9)]
            with self.assertRaises(ot.OnlineTtsError) as ctx:
                ot._http(req, "Voices")
            self.assertIn("cut off", str(ctx.exception))
            self.replies = [http.client.RemoteDisconnected("closed"), b"ok"]
            self.assertEqual(cloud._http(req, "Reader"), b"ok")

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

    def test_gemini(self):
        from sharadareader.ocr import cloud
        cloud.set_key(self.cfg, "gemini_api_key", "ocr-gemini-key")
        self.assertEqual(ot.get_key(self.cfg, "gemini_tts"), "ocr-gemini-key", "Gemini TTS takes the OCR key")
        self.assertEqual([v.id for v in ot.list_voices("gemini_tts", "")][:2], ["Kore", "Zephyr"])
        pcm = b"\3\0" * 2400
        self.replies = [{"candidates": [{"content": {"parts": [{"inlineData": {
                            "mimeType": "audio/L16;codec=pcm;rate=24000",
                            "data": base64.b64encode(pcm).decode()}}]}}]},
                        {"candidates": [{"content": {"parts": [{"inlineData": {
                            "mimeType": "audio/wav", "data": base64.b64encode(wav_bytes(0.1, 24000)).decode()}}]}}]}]
        sp = {"synth": "gemini_tts", "voice": "Puck", **ot.speech_settings(self.cfg, "gemini_tts")}
        synth = ab.make_synth(sp)
        self.assertEqual(synth.name, "Google Gemini Puck")
        out = TMP / "gm.wav"
        synth.for_text(KANNADA)
        synth.to_wav(KANNADA, out)
        req = self.calls[0]
        self.assertEqual(req.full_url, "https://generativelanguage.googleapis.com/v1beta/models/"
                                       "gemini-3.8-flash-tts:generateContent")
        self.assertEqual(req.get_header("X-goog-api-key"), "ocr-gemini-key")
        body = self._body(req)
        self.assertEqual(body["contents"][0]["parts"][0]["text"], KANNADA)
        self.assertEqual(body["generationConfig"]["responseModalities"], ["AUDIO"])
        self.assertEqual(body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]
                         ["voiceName"], "Puck")
        with wave.open(str(out)) as w:
            self.assertEqual(w.getframerate(), 24000)
            self.assertAlmostEqual(w.getnframes() / 24000, 0.1, places=2)
        synth.to_wav("Hello.", out)                        # a WAV answer is taken too
        self.replies = [{"candidates": [{"finishReason": "OTHER"}]}]
        with self.assertRaises(ab.AudioError) as ctx:
            synth.to_wav("Hello.", out)
        self.assertIn("no audio (OTHER)", str(ctx.exception))

    def test_busy_then_daily_limit(self):
        busy = urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, io.BytesIO(
            b'{"error": {"message": "Quota exceeded for requests per minute. Please retry in 0.01s."}}'))
        ok = {"candidates": [{"content": {"parts": [{"inlineData": {
            "data": base64.b64encode(b"\0\0" * 240).decode()}}]}}]}
        self.replies = [busy, ok]
        synth = ab.make_synth(self._speech("gemini_tts"))
        synth.to_wav("Hello.", TMP / "busy.wav")
        self.assertEqual(len(self.calls), 2, "asked again after the pause the service named")
        daily = urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, io.BytesIO(
            b'{"error": {"message": "Quota exceeded for metric generate_requests_per_model_per_day"}}'))
        self.replies = [daily]
        with self.assertRaises(ab.AudioError) as ctx:
            synth.to_wav("Hello.", TMP / "busy.wav")
        self.assertEqual(len(self.calls), 3, "a daily limit is not asked again")
        self.assertIn("limit for today", str(ctx.exception))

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

    def test_ibm(self):
        self.replies = [b"\1\0" * 2205,
                        {"voices": [{"name": "de-DE_BirgitV3Voice", "language": "de-DE", "gender": "female"},
                                    {"name": "en-US_MichaelV3Voice", "language": "en-US", "gender": "male"}]}]
        url = "https://api.eu-gb.text-to-speech.watson.cloud.ibm.com/instances/abc-1"
        ot.set_region(self.cfg, "ibm_tts", url + "/")
        synth = ab.make_synth(self._speech("ibm_tts", rate=5, volume=50))
        synth.for_text("Hello.")
        synth.to_wav("Hello.", TMP / "ibm.wav")
        self.assertEqual(synth.missing, set())
        req = self.calls[0]
        self.assertEqual(req.full_url, url + "/v1/synthesize?rate_percentage=100")
        self.assertEqual(req.get_header("Accept"), "audio/l16;rate=22050;endianness=little-endian")
        self.assertEqual(base64.b64decode(req.get_header("Authorization").split()[1]), b"apikey:secret-key-123")
        with wave.open(str(TMP / "ibm.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (22050, 2205))
        synth.for_text(KANNADA)
        self.assertEqual(synth.missing, {"Kannada"}, "IBM has no Indian language: the user is told")
        voices = ot.list_voices("ibm_tts", "k", url)
        self.assertEqual([v.id for v in voices], ["en-US_MichaelV3Voice", "de-DE_BirgitV3Voice"])
        self.assertEqual(ot.ibm_base("us-south"), "https://api.us-south.text-to-speech.watson.cloud.ibm.com")
        for bad in ("", "http://api.us-south.text-to-speech.watson.cloud.ibm.com", "https://example.com/x",
                    "https://example.com/?.watson.cloud.ibm.com", "https://a@example.com"):
            with self.assertRaises(ab.AudioError):
                ot.ibm_base(bad)

    def test_what_is_missing(self):
        self.assertEqual(ot.missing_setup(self.cfg, "sapi"), "")
        self.assertEqual(ot.missing_setup(self.cfg, "azure_tts"), "API key not configured")
        ot.set_key(self.cfg, "azure_tts", "k")
        self.assertEqual(ot.missing_setup(self.cfg, "azure_tts"), "region or address not configured")
        self.cfg["audio_export"]["azure_tts_region"] = "centralindia"       # as 5.2.0 stored it
        self.assertEqual(ot.missing_setup(self.cfg, "azure_tts"), "")
        self.assertEqual(ot.speech_settings(self.cfg, "azure_tts")["region"], "centralindia")
        self.assertEqual(self.calls, [])

    def test_check_key(self):
        self.replies = [{"name": "models/gemini-3.8-flash-tts"}]
        self.assertEqual(len(ot.check_key("gemini_tts", "k1")), len(ot.GEMINI_VOICES))
        self.assertEqual(self.calls[0].full_url,
                         "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts")
        self.assertEqual(self.calls[0].get_method(), "GET")
        self.replies = [{"audios": [base64.b64encode(wav_bytes()).decode()]}]
        self.assertTrue(ot.check_key("sarvam_tts", "k2"))
        self.assertEqual(self._body(self.calls[1])["text"], ot.SAMPLE_WORD)
        self.replies = [urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, io.BytesIO(b"{}"))]
        with self.assertRaises(ab.AudioError) as ctx:
            ot.check_key("elevenlabs", "wrong-key")
        self.assertNotIn("wrong-key", str(ctx.exception))
        with self.assertRaises(ab.AudioError):
            ot.check_key("google_tts", "")

    def test_voice_list_is_kept(self):
        self.assertEqual(ot.known_voices("elevenlabs"), [])
        ot.remember_voices("elevenlabs", [ot.OnlineVoice("v1", "ಆಶಾ", "kn")])
        ot.remember_voices("google_tts", [ot.OnlineVoice("g1", "G", "hi-IN")])
        self.assertEqual(ot.known_voices("elevenlabs"), [ot.OnlineVoice("v1", "ಆಶಾ", "kn")])
        self.assertEqual(ot.known_voices("gemini_tts")[0].id, "Kore")
        ot._voices_file().write_text("broken", "utf-8")
        self.assertEqual(ot.known_voices("elevenlabs"), [])

    def test_nothing_to_read_is_not_sent(self):
        synth = ab.make_synth(self._speech("google_tts"))
        synth.for_text("* * *")
        synth.to_wav("* * *", TMP / "stars.wav")
        self.assertEqual(self.calls, [])
        with wave.open(str(TMP / "stars.wav")) as w:
            self.assertGreater(w.getnframes(), 0)

    def test_unfinished_book_goes_on(self):
        """The internet or the free allowance ends half way: the next try asks only for the rest."""
        pages = [[Block(HEADING, "One", 1), Block(PARAGRAPH, "First."), Block(PARAGRAPH, "Second.")]]
        ok = {"audioContent": base64.b64encode(wav_bytes()).decode()}
        self.replies = [ok, ok, urllib.error.URLError("no network")]
        folder = TMP / "daisy_again"
        with self.assertRaises(ab.AudioError) as ctx:
            ab.export_daisy(pages, str(folder), "Book", self._speech("google_tts"), "en")
        self.assertEqual(ctx.exception.pieces, 2)
        self.assertFalse(folder.exists(), "no half book is left")
        self.assertEqual(len(list(ot.pieces_dir().iterdir())), 2)
        self.replies = [ok]
        ab.export_daisy(pages, str(folder), "Book", self._speech("google_tts"), "en")
        self.assertEqual(len(self.calls), 4, "only the missing paragraph was asked for")
        self.assertEqual(list(ot.pieces_dir().iterdir()), [], "a finished book keeps nothing")
        # another voice does not take the kept pieces; old ones are deleted
        old = ot.pieces_dir() / "old.wav"
        old.write_bytes(b"x")
        os.utime(old, (1, 1))
        ot.tidy_pieces()
        self.assertFalse(old.exists())

    def test_no_folder_left_without_a_key(self):
        pages = [[Block(PARAGRAPH, "Text.")]]
        for make in (lambda: ab.export_daisy(pages, str(TMP / "nokey"), "B", {"synth": "google_tts"}, "en"),
                     lambda: ab.save_text_audio(pages, None, str(TMP / "nokey"), "B", {"synth": "google_tts"},
                                                {"format": "wav"})):
            with self.assertRaises(ab.AudioError):
                make()
            self.assertFalse((TMP / "nokey").exists())

    def test_daisy_with_an_online_voice(self):
        pages = [[Block(HEADING, "One", 1), Block(PARAGRAPH, "First."), Block(PARAGRAPH, KANNADA)]]
        self.replies = [{"audioContent": base64.b64encode(wav_bytes()).decode()} for _ in range(3)]
        folder = TMP / "daisy_online"
        ab.export_daisy(pages, str(folder), "Book", self._speech("google_tts"), "kn")
        self.assertTrue((folder / "ncc.html").exists())
        self.assertEqual(len(self.calls), 3)


if __name__ == "__main__":
    unittest.main()
