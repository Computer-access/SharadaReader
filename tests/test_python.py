"""Python tests for Sharada Reader (run with test.cmd).

Set SHARADA_SKIP_GUI=1 to skip the GUI smoke test and SHARADA_GOOGLE_KEY=<key> to
also test Google Cloud Vision.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="sharada_test_"))
# isolated settings and logs; OCR data comes from the program's data folder
os.environ["SHARADA_HOME"] = str(TMP / "home")

sys.path.insert(0, str(Path(__file__).resolve().parent))   # indic_samples
from sharadareader import native  # noqa: E402
from sharadareader.config import Config  # noqa: E402
from sharadareader.document import (BOLD, HEADING, ITALIC, LIST_ITEM, PARAGRAPH, TABLE,  # noqa: E402
                                    Block, paginate, parse, serialize)
from sharadareader import exporters, importers  # noqa: E402

KANNADA = "ಕನ್ನಡ"   # "Kannada" in Kannada script
SAMPLE_KANNADA_TEXT = " ".join([KANNADA] * 8)


def sample_blocks():
    return [Block(HEADING, "Annual Report", 1, "c"),
            Block(PARAGRAPH, "First paragraph with some text.", 0, "j"),
            Block(LIST_ITEM, "apples"), Block(LIST_ITEM, "oranges"),
            Block(TABLE, rows=[["Name", "Age"], ["Ravi", "30"]]),
            Block(HEADING, "Details " + KANNADA, 2),
            Block(PARAGRAPH, "Right aligned " + KANNADA, 0, "r", 1)]


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.lib = native.lib()

    def test_version(self):
        self.assertRegex(self.lib.version, r"^\d+\.\d+\.\d+$")

    def test_find_kannada_offsets_match_python(self):
        text = f"abc {KANNADA} x {KANNADA}"
        hits = self.lib.find_all(text, KANNADA)
        self.assertEqual([text[s:s + l] for s, l in hits], [KANNADA, KANNADA])

    def test_find_flags(self):
        t = "Cat cat CATALOG"
        self.assertEqual(len(self.lib.find_all(t, "cat")), 3)
        self.assertEqual(len(self.lib.find_all(t, "cat", native.FIND_WHOLE_WORD)), 2)
        self.assertEqual(len(self.lib.find_all(t, "cat", native.FIND_MATCH_CASE)), 1)
        self.assertEqual(self.lib.find_all("a1b a22b", "a?b", native.FIND_WILDCARD), [(0, 3)])

    def test_protect_roundtrip(self):
        p = self.lib.protect("secret-123")
        self.assertNotIn("secret-123", p)
        self.assertEqual(self.lib.unprotect(p), "secret-123")

    def test_stats_and_sentences(self):
        st = self.lib.text_stats("One two. Three four five!")
        self.assertEqual(st["words"], 5)
        self.assertEqual(st["sentences"], 2)
        self.assertEqual(len(self.lib.split_sentences("A b. C d? E")), 3)

    def test_decode_text(self):
        self.assertEqual(self.lib.decode_text("café".encode("cp1252")), "café")
        self.assertEqual(self.lib.decode_text(("﻿" + KANNADA).encode("utf-16-le")), KANNADA)
        self.assertEqual(self.lib.decode_text(KANNADA.encode("utf-8")), KANNADA)


class ModelTests(unittest.TestCase):
    def test_serialize_roundtrip(self):
        blocks = sample_blocks()
        back = parse(serialize(blocks))
        self.assertEqual([b.kind for b in back], [b.kind for b in blocks])
        self.assertEqual(back[4].rows, [["Name", "Age"], ["Ravi", "30"]])
        self.assertEqual(back[0].align, "c")
        self.assertEqual(back[6].flags, 1)

    def test_paginate(self):
        blocks = [Block(PARAGRAPH, "x" * 100) for _ in range(10)]
        pages = paginate(blocks, 250)
        self.assertGreater(len(pages), 3)
        self.assertEqual(sum(len(p) for p in pages), 10)


class ExportImportTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(TMP / "cfg.json")
        self.pages = [sample_blocks()[:5], sample_blocks()[5:]]

    def _export(self, fmt):
        path = str(TMP / f"out.{fmt}")
        exporters.export(self.pages, path, fmt, "Report", self.cfg)
        self.assertTrue(os.path.getsize(path) > 0)
        return path

    def test_docx_roundtrip(self):
        path = self._export("docx")
        doc = importers.load_document(path, self.cfg)
        blocks = [b for p in doc.pages for b in p.blocks]
        heads = [b for b in blocks if b.kind == HEADING]
        self.assertEqual(heads[0].text, "Annual Report")
        self.assertEqual(heads[0].align, "c")
        self.assertEqual(heads[1].level, 2)
        self.assertTrue(any(b.kind == TABLE and b.rows[1] == ["Ravi", "30"] for b in blocks))
        self.assertTrue(any(b.kind == LIST_ITEM for b in blocks))
        self.assertEqual(doc.page_count, 2)

    def test_rtf_roundtrip(self):
        path = self._export("rtf")
        doc = importers.load_document(path, self.cfg)
        blocks = [b for p in doc.pages for b in p.blocks]
        self.assertEqual(blocks[0].kind, HEADING)
        self.assertEqual(blocks[0].align, "c")
        self.assertTrue(any(KANNADA in b.text for b in blocks))
        self.assertTrue(any(b.kind == TABLE for b in blocks))
        self.assertEqual(doc.page_count, 2)

    def test_html_roundtrip(self):
        path = self._export("html")
        html = Path(path).read_text("utf-8")
        self.assertIn("<h1 style=\"text-align:center\">Annual Report</h1>", html)
        doc = importers.load_document(path, self.cfg)
        blocks = [b for p in doc.pages for b in p.blocks]
        self.assertEqual(blocks[0].kind, HEADING)
        self.assertTrue(any(b.kind == TABLE for b in blocks))

    def test_text_and_markdown(self):
        txt = Path(self._export("txt")).read_text("utf-8")
        self.assertIn("Annual Report", txt)
        self.assertIn("Ravi\t30", txt)
        md_path = self._export("md")
        doc = importers.load_document(md_path, self.cfg)
        blocks = [b for p in doc.pages for b in p.blocks]
        self.assertEqual((blocks[0].kind, blocks[0].level), (HEADING, 1))
        self.assertTrue(any(b.kind == TABLE for b in blocks))

    def test_plain_text_structure(self):
        p = TMP / "plain.txt"
        p.write_text("INTRODUCTION\n\nThis is text.\n\n1.1 Scope Of Work\n- one\n- two\n", "utf-8")
        doc = importers.load_document(str(p), self.cfg)
        kinds = [(b.kind, b.level) for b in doc.pages[0].blocks]
        self.assertIn((HEADING, 1), kinds)
        self.assertIn((HEADING, 2), kinds)
        self.assertEqual(sum(1 for k, _ in kinds if k == LIST_ITEM), 2)

    def test_pdf_structure(self):
        import pymupdf
        path = TMP / "sample.pdf"
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 80), "Big Title", fontsize=26, fontname="hebo")
        y = 130
        for i in range(6):
            page.insert_text((72, y), f"Body line number {i} with ordinary sized text here.",
                             fontsize=11)
            y += 14
        page.insert_text((72, y + 30), "Section Two", fontsize=18, fontname="hebo")
        pdf.new_page()                                   # empty page -> needs OCR
        pdf.save(str(path))
        pdf.close()
        doc = importers.load_document(str(path), self.cfg)
        self.assertEqual(doc.page_count, 2)
        first = doc.ensure_page(0).blocks
        heads = [(b.text, b.level) for b in first if b.kind == HEADING]
        self.assertEqual(heads[0], ("Big Title", 1))
        self.assertEqual(heads[1], ("Section Two", 2))
        self.assertTrue(doc.ensure_page(1).needs_ocr)
        self.assertIsNotNone(doc.render_image(1, 72))
        body = [b.text for b in first if b.kind == PARAGRAPH]
        # the lines stay one below the other, as in the PDF
        self.assertIn("text here.\nBody line number 1", "\n".join(body))
        doc.close()
        self.cfg["general"]["keep_line_breaks"] = False         # joined into one paragraph
        doc = importers.load_document(str(path), self.cfg)
        body = [b.text for b in doc.ensure_page(0).blocks if b.kind == PARAGRAPH]
        self.assertIn("text here. Body line number 1", " ".join(body))
        doc.close()
        self.cfg["general"]["keep_line_breaks"] = True
        native.keep_lines = True

    def test_scan_with_page_number_needs_ocr(self):
        """A scanned page whose text layer is only "12" is a scanned page (OCR all pages and
        auto OCR read it); a text page with a short title is not."""
        import io as _io
        import pymupdf
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (600, 800), "white").save(buf, "PNG")
        path = TMP / "scan_number.pdf"
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_image(page.rect, stream=buf.getvalue())
        page.insert_text((290, 820), "12", fontsize=10)
        page = pdf.new_page()
        page.insert_text((72, 80), "Chapter One", fontsize=20)
        pdf.save(str(path))
        pdf.close()
        doc = importers.load_document(str(path), self.cfg)
        self.assertTrue(doc.ensure_page(0).needs_ocr)
        self.assertFalse(doc.ensure_page(1).needs_ocr)
        from sharadareader.app import MainFrame
        self.assertTrue(MainFrame._needs_ocr(doc.pages[0]))
        self.assertFalse(MainFrame._needs_ocr(doc.pages[1]))
        doc.pages[0].blocks, doc.pages[0].needs_ocr, doc.pages[0].source = [], False, "ocr"
        self.assertFalse(MainFrame._needs_ocr(doc.pages[0]))      # OCR found nothing: done
        doc.close()

    def test_text_lines_kept(self):
        p = TMP / "lines.txt"
        p.write_text("Rama went to the forest with his brother and his wife Sita\n"
                     "and they lived there for fourteen years in a small hut\n"
                     "near the river Godavari.\n", "utf-8")
        doc = importers.load_document(str(p), self.cfg)
        text = doc.pages[0].blocks[0].text
        self.assertEqual(text.count("\n"), 2)
        self.cfg["general"]["keep_line_breaks"] = False
        doc = importers.load_document(str(p), self.cfg)
        self.assertNotIn("\n", doc.pages[0].blocks[0].text)
        self.cfg["general"]["keep_line_breaks"] = True
        native.keep_lines = True

    def test_file_types(self):
        g = self.cfg["general"]
        self.assertTrue(importers.is_supported("a.pdf", self.cfg))
        self.assertTrue(importers.is_supported("a.PNG", self.cfg))
        self.assertFalse(importers.is_supported("a.exe", self.cfg))
        g["file_types"] = ["pdf", "text"]
        try:
            self.assertTrue(importers.is_supported("a.pdf", self.cfg))
            self.assertTrue(importers.is_supported("b.txt", self.cfg))
            self.assertFalse(importers.is_supported("c.docx", self.cfg))
            self.assertFalse(importers.is_supported("d.jpg", self.cfg))
            self.assertFalse(importers.is_supported("e.md", self.cfg))
            self.assertEqual(importers.group_of("d.jpg"), "image")
            wild = importers.open_wildcard(self.cfg)
            self.assertIn("*.pdf", wild)
            self.assertNotIn("*.docx", wild)
            self.assertNotIn("*.png", wild)
            g["file_types"] = ["nonsense"]            # unknown keys: everything stays on
            self.assertTrue(importers.is_supported("c.docx", self.cfg))
        finally:
            g["file_types"] = []


class OcrTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(TMP / "ocr.json")

    @staticmethod
    def text_image(text="Hello Sharada Reader 2026", angle=0.0):
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (1400, 600), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 44)
        except OSError:
            font = ImageFont.load_default()
        for i in range(5):
            d.text((60, 60 + i * 100), f"{text} line {i + 1}", fill="black", font=font)
        return img.rotate(angle, expand=True, fillcolor="white") if angle else img

    def test_deskew_straightens(self):
        from sharadareader.ocr.preprocess import prepare
        lib = native.lib()
        tilted = self.text_image(angle=3.0)
        g = tilted.convert("L")
        self.assertGreater(abs(lib.estimate_skew(g.tobytes(), *g.size)), 2.0)
        fixed = prepare(tilted, {"deskew": True, "contrast": True})
        self.assertLess(abs(lib.estimate_skew(fixed.tobytes(), *fixed.size)), 0.6)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    @unittest.skipIf(os.environ.get("CI"), "Chrome OCR is not set up on build machines")
    def test_chrome_windows_ocr(self):
        from sharadareader.ocr import ChromeOcrEngine, recognize_image
        eng = ChromeOcrEngine(self.cfg)
        ok, msg = eng.check()
        self.assertTrue(ok, msg)
        blocks = recognize_image(self.text_image(), self.cfg, eng)
        text = " ".join(b.plain() for b in blocks)
        self.assertIn("Sharada", text)

    def test_page_furniture(self):
        """Page numbers and running headers are left out of OCR text, and kept on request."""
        from sharadareader.ocr import recognize_image, reset_book_memory

        body = ("तत्र च सार्थकत्वोपगमसम्भवे तत्परित्यागस्य अनुचितत्वात् सति तात्पर्ये "
                "तद्बोधस्य आनुभविकत्वात् च इति एवं त्रयः समुदिताः हेतवः")
        pages = {11: f"व्युत्पत्तिवादः\n{body}\n१२", 12: f"व्युत्पत्तिवादः\n{body}\n१३",
                 22: f"तृतीयाविभक्त्यर्थविचारः 5\n{body}"}

        class Fake:
            key = "fake"
            text = ""

            def wants_preprocessing(self):
                return False

            def recognize(self, img):
                return self.text

        eng, cfg = Fake(), self.cfg
        def run(page):
            eng.text = pages[page]
            return "\n".join(b.plain() for b in recognize_image(None, cfg, eng, page=page))

        reset_book_memory()
        first = run(11)
        self.assertNotIn("१२", first)                    # page number gone at once
        self.assertIn("व्युत्पत्तिवादः", first)           # header unknown on the first page
        second = run(12)
        self.assertNotIn("व्युत्पत्तिवादः", second)       # repeated header gone
        self.assertNotIn("१३", second)
        self.assertNotIn("विचारः", run(22))              # header with a page number
        cfg["ocr"]["remove_page_numbers"] = cfg["ocr"]["remove_page_headers"] = False
        try:
            kept = run(12)
            self.assertIn("व्युत्पत्तिवादः", kept)
            self.assertIn("१३", kept)
        finally:
            cfg["ocr"]["remove_page_numbers"] = cfg["ocr"]["remove_page_headers"] = True
        reset_book_memory()

    def test_tesseract(self):
        from sharadareader.ocr import TesseractEngine, recognize_image
        eng = TesseractEngine(self.cfg)
        ok, msg = eng.check()
        if not ok:
            self.skipTest(msg)
        text = " ".join(b.plain() for b in recognize_image(self.text_image(), self.cfg, eng))
        self.assertIn("Sharada", text)

    def test_google(self):
        key = os.environ.get("SHARADA_GOOGLE_KEY")
        if not key:
            self.skipTest("set SHARADA_GOOGLE_KEY to test Google Cloud Vision")
        from sharadareader.ocr import GoogleVisionEngine
        from sharadareader.ocr.google_vision import set_api_key
        set_api_key(self.cfg, key)
        self.assertIn("Sharada", GoogleVisionEngine(self.cfg).recognize(self.text_image()))


class IndicTests(unittest.TestCase):
    """Indian languages: purification, language tags and OCR accuracy."""

    def test_clean_indic(self):
        from sharadareader.ocr.indic import clean_indic
        # Malayalam old chillu + Tamil ZWNJ + Kannada zero-for-anusvara + danda
        self.assertEqual(clean_indic("പുസ്തകങ്ങള്‍"),
                         "പുസ്തകങ്ങൾ")
        self.assertEqual(clean_indic("தமிழ்‌ உ"),
                         "தமிழ் உ")
        self.assertEqual(clean_indic("ಒ೦ದು"), "ಒಂದು")
        self.assertEqual(clean_indic("जयते ||"), "जयते ॥")
        # NFC: Tamil two-part vowel sign composed
        self.assertEqual(clean_indic("கொ"), "கொ")

    def test_language_tables(self):
        from sharadareader.ocr.indic import google_hints, language_tag
        from sharadareader.ocr.tesseract import download_list, models_for
        self.assertEqual(models_for(["kan", "eng"]), ["kan", "script/Kannada", "eng"])
        self.assertEqual(models_for(["san", "hin"]), ["san", "script/Devanagari", "hin"])
        self.assertIn("script/Malayalam", download_list(["auto"]))
        self.assertEqual(google_hints(["kan", "eng"]), ["kn", "en"])
        self.assertEqual(language_tag(KANNADA + " abc"), "kn")
        self.assertEqual(language_tag("तमिल"), "hi")

    def test_export_language(self):
        cfg = Config(TMP / "lang.json")
        path = str(TMP / "kn.html")
        exporters.export([[Block(PARAGRAPH, KANNADA * 3)]], path, "html", "x", cfg)
        self.assertIn('<html lang="kn">', Path(path).read_text("utf-8"))
        dpath = str(TMP / "kn.docx")
        exporters.export([[Block(PARAGRAPH, KANNADA)]], dpath, "docx", "x", cfg)
        import zipfile
        xml = zipfile.ZipFile(dpath).read("word/styles.xml").decode("utf-8")
        self.assertIn('w:bidi="kn-IN"', xml)
        self.assertIn('w:cs="Nirmala UI"', xml)

    def test_config_migration(self):
        import json
        p = TMP / "old.json"
        p.write_text(json.dumps({"ocr": {"languages": ["eng"], "tessdata_quality": "fast",
                                         "engine": "chrome"},
                                 "view": {"font_face": "Segoe UI"}}), "utf-8")
        cfg = Config(p)
        self.assertEqual(cfg["ocr"]["engine"], "chrome", "accurate by default (Tesseract when Chrome OCR is missing)")
        self.assertEqual(cfg["ocr"]["languages"], ["auto"])
        self.assertEqual(cfg["ocr"]["tessdata_quality"], "best")
        self.assertEqual(cfg["view"]["font_face"], "Nirmala UI")
        p.write_text(json.dumps({"version": 3, "ocr": {"engine": "tesseract", "accuracy": "fast"}}), "utf-8")
        cfg = Config(p)
        self.assertEqual((cfg["ocr"]["engine"], cfg["ocr"]["accuracy"]), ("chrome", "recommended"))
        self.assertTrue(cfg["ocr"]["flatten_light"] and cfg["ocr"]["normalize_size"])
        p.write_text(json.dumps({"version": 4, "ocr": {"engine": "tesseract"}}), "utf-8")
        self.assertEqual(Config(p)["ocr"]["engine"], "tesseract", "a choice made after version 4 stays")

    def test_old_font_pdf_is_ocrd(self):
        """A PDF whose text layer is Nudi-font garbage must be treated as needing OCR,
        and OCR must give the real Kannada text."""
        import wx
        from indic_samples import SAMPLES, cer, old_font_pdf
        from sharadareader.ocr import TesseractEngine, recognize_page
        app = wx.App(False)
        try:
            path = TMP / "oldfont.pdf"
            old_font_pdf(path)
            cfg = Config(TMP / "oldfont.json")
            doc = importers.load_document(str(path), cfg)
            page = doc.ensure_page(0)
            self.assertTrue(page.garbled)
            self.assertTrue(page.needs_ocr)
            eng = TesseractEngine(cfg)
            if not eng.check()[0]:
                self.skipTest(eng.check()[1])
            text = " ".join(b.plain() for b in recognize_page(doc, 0, cfg, eng))
            self.assertLess(cer(SAMPLES["kan"][1], text), 0.03, text)
            doc.close()
        finally:
            app.Destroy()

    def test_chrome_engine_for_indic(self):
        """Chrome OCR reads Indian scripts with Chrome's OCR library; without it (Windows OCR
        only) Indian pages go to Tesseract."""
        from sharadareader.ocr import TesseractEngine, create_engine
        from sharadareader.ocr.screenai import ScreenAi
        cfg = Config(TMP / "chrome.json")
        cfg["ocr"]["engine"] = "chrome"
        if not TesseractEngine(cfg).exe():
            self.skipTest("Tesseract is not installed")
        indic = "chrome" if ScreenAi.available() else "tesseract"
        for langs, want in ((["auto"], indic), (["kan"], indic),
                            (["san", "eng"], indic), (["eng"], "chrome")):
            cfg["ocr"]["languages"] = langs
            self.assertEqual(create_engine(cfg).key, want, langs)

    def test_auto_remembers_book_language(self):
        """Second page of the same book: one OCR pass (no detection), same models."""
        import wx
        from unittest import mock
        from indic_samples import SAMPLES, degrade, render
        from sharadareader.ocr import TesseractEngine, recognize_image
        cfg = Config(TMP / "mem.json")
        if not TesseractEngine(cfg).check()[0]:
            self.skipTest("Tesseract or language data missing")
        app = wx.App(False)
        try:
            TesseractEngine.reset_memory()
            img = degrade(render(SAMPLES["kan"][1]))
            e1 = TesseractEngine(cfg)
            recognize_image(img, cfg, e1)
            e2 = TesseractEngine(cfg)
            with mock.patch.object(TesseractEngine, "_osd_script",
                                   side_effect=AssertionError("detected again")), \
                    mock.patch.object(TesseractEngine, "_race_script",
                                      side_effect=AssertionError("detected again")):
                recognize_image(img, cfg, e2)
            self.assertGreater(e2.last_confidence, 80)
            self.assertEqual(e2.last_models, e1.last_models)
            # a page in another script is detected again automatically
            e3 = TesseractEngine(cfg)
            recognize_image(degrade(render(SAMPLES["tel"][1])), cfg, e3)
            self.assertEqual(e3.last_models[0], "tel")
        finally:
            app.Destroy()

    def test_garbage_score(self):
        from indic_samples import NUDI_GARBAGE
        from sharadareader.ocr.indic import looks_garbled
        self.assertTrue(looks_garbled(NUDI_GARBAGE))
        self.assertTrue(looks_garbled("Hkkjr ,d fo'kky ns'k gSA ;gk¡ vusd Hkk\"kk,¡ cksyh tkrh gSaA"))
        self.assertFalse(looks_garbled("This is a normal English sentence about reading books."))
        self.assertFalse(looks_garbled(SAMPLE_KANNADA_TEXT))

    def test_indic_ocr_accuracy(self):
        """Every language, explicit and automatic, on a degraded scan: error < 3 %."""
        import wx
        from indic_samples import SAMPLES, cer, degrade, render
        from sharadareader.ocr import TesseractEngine, recognize_image
        from sharadareader.ocr.tesseract import installed_languages
        cfg = Config(TMP / "indic.json")
        eng = TesseractEngine(cfg)
        exe = eng.exe()
        if not exe:
            self.skipTest("Tesseract is not installed")
        have = installed_languages(exe)
        app = wx.App(False)
        try:
            tested = 0
            for code, (name, truth) in SAMPLES.items():
                if code not in have:
                    continue
                img = degrade(render(truth))
                for langs in ([code], ["auto"]):
                    TesseractEngine.reset_memory()          # each sample is a new "book"
                    cfg["ocr"]["languages"] = langs
                    cfg["ocr"]["devanagari_language"] = "auto"
                    e = TesseractEngine(cfg)
                    text = " ".join(b.plain() for b in recognize_image(img, cfg, e))
                    with self.subTest(language=name, mode=langs[0]):
                        self.assertLess(cer(truth, text), 0.03, text)
                        self.assertEqual(e.last_models[0], code)   # auto picked the language
                    tested += 1
            if not tested:
                self.skipTest("no Indian language data installed")
        finally:
            app.Destroy()


class SaveInPlaceTests(unittest.TestCase):
    """Ctrl+S on an opened .txt / .md / .rtf writes the text back into that file."""

    def setUp(self):
        self.cfg = Config(TMP / "inplace.json")

    def _roundtrip(self, name: str, data: bytes):
        path = TMP / name
        path.write_bytes(data)
        doc = importers.load_document(str(path), self.cfg)
        fmt = exporters.SOURCE_FORMATS[doc.kind]
        pages = [p.blocks for p in doc.pages]
        exporters.export(pages, str(path), fmt, doc.title, self.cfg, source=doc.source)
        return doc, path.read_bytes()

    def test_text_file_keeps_lines_and_encoding(self):
        text = ("CHAPTER ONE\r\n\r\nधर्मक्षेत्रे कुरुक्षेत्रे\r\nसमवेता युयुत्सवः ॥ १ ॥\r\n\r\n"
                "- apples\r\n- oranges\r\n\r\nA paragraph " + KANNADA + ".\r\n")
        doc, out = self._roundtrip("inplace.txt", b"\xef\xbb\xbf" + text.encode("utf-8"))
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"))           # BOM kept
        back = out[3:].decode("utf-8")
        self.assertEqual(back, text)                               # unchanged text, CR LF kept
        # an edit is written into the file, with nothing added
        doc.pages[0].blocks[-1].text = "Edited " + KANNADA + "."
        exporters.export([p.blocks for p in doc.pages], str(TMP / "inplace.txt"), "src-txt",
                         doc.title, self.cfg, source=doc.source)
        back = (TMP / "inplace.txt").read_bytes()[3:].decode("utf-8")
        self.assertIn("Edited " + KANNADA, back)
        self.assertNotIn("Page", back)

    def test_markdown_file(self):
        md = "# Title\n\nSome text.\n\n- one\n- two\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n"
        _, out = self._roundtrip("inplace.md", md.encode("utf-8"))
        self.assertEqual(out.decode("utf-8"), md)

    def test_rtf_file(self):
        path = TMP / "inplace_src.rtf"
        exporters.export([sample_blocks()], str(path), "rtf", "R", self.cfg)
        doc, out = self._roundtrip("inplace_src.rtf", path.read_bytes())
        self.assertTrue(out.startswith(b"{\\rtf1"))
        again = importers.load_document(str(TMP / "inplace_src.rtf"), self.cfg)
        self.assertEqual([b.text for p in again.pages for b in p.blocks][:2],
                         [b.text for p in doc.pages for b in p.blocks][:2])


class TranslationTests(unittest.TestCase):
    def test_kannada_and_hindi(self):
        from sharadareader import i18n
        try:
            self.assertTrue(i18n.load("kn"))
            self.assertEqual(i18n.tr("&File"), "ಕಡತ (&F)")              # access key kept
            self.assertEqual(i18n.tr("&Open...\tCtrl+O"), "ತೆರೆ... (&O)\tCtrl+O")
            self.assertEqual(i18n.tr("Page 5 of 20"), "ಪುಟ 5 / 20")       # pattern
            self.assertEqual(i18n.tr("O&CR"), "O&CR")                      # same in Kannada
            self.assertEqual(i18n.tr("Not in the catalog"), "Not in the catalog")
            self.assertEqual(i18n.tr("Saved C:\\a & b.docx"), "ಉಳಿಸಲಾಗಿದೆ: C:\\a & b.docx")
            self.assertTrue(i18n.load("hi"))
            self.assertEqual(i18n.tr("&Help"), "सहायता (&H)")
            import json
            for lang in ("kn", "hi"):                                       # valid files
                data = json.loads((i18n.LOCALE_DIR / f"{lang}.json").read_text("utf-8"))
                self.assertGreater(len(data["texts"]), 300)
        finally:
            i18n.load("en")
        self.assertEqual(i18n.tr("&File"), "&File")

    def test_locale_files_are_made_from_the_table(self):
        """A text added to the JSON files only would be lost the next time make_locales.py runs."""
        import importlib.util
        root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location("make_locales", root / "tools" / "make_locales.py")
        ml = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ml)
        for i, lang in ((1, "kn"), (2, "hi")):
            data = json.loads((root / "sharadareader" / "locale" / f"{lang}.json").read_text("utf-8"))
            self.assertEqual(data["texts"], {row[0]: row[i] for row in ml.T if row[i]}, lang)
            self.assertEqual(data["patterns"], [list(p) for p in ml.PATTERNS[lang]], lang)

    def test_online_voice_texts_are_translated(self):
        from sharadareader import audiobook, online_tts
        root = Path(__file__).resolve().parent.parent
        for lang in ("kn", "hi"):
            texts = json.loads((root / "sharadareader" / "locale" / f"{lang}.json").read_text("utf-8"))["texts"]
            for t in audiobook.SYNTHS.values():
                self.assertIn(t, texts)
            for p in online_tts.PROVIDERS.values():
                for t in (p.info, p.region_label.replace("&", ""), p.region_missing):
                    if t:
                        self.assertIn(t, texts)


class TranslitTests(unittest.TestCase):
    def test_scripts(self):
        from sharadareader.translit import transliterate as t
        self.assertEqual(t("ಕನ್ನಡ", "devanagari"), "कन्नड")
        self.assertEqual(t("कन्नड", "kannada"), "ಕನ್ನಡ")
        self.assertEqual(t("संस्कृतम्", "iast"), "saṃskṛtam")
        self.assertEqual(t("संस्कृतम्", "hk"), "saMskRtam")
        self.assertEqual(t("saṃskṛtam", "devanagari", "iast"), "संस्कृतम्")
        self.assertEqual(t("rAmAyaNa", "kannada", "hk"), "ರಾಮಾಯಣ")
        self.assertEqual(t("kShatriya GYAna", "devanagari", "itrans"), "क्षत्रिय ज्ञान")
        self.assertEqual(t("Hello ಕನ್ನಡ 123 ೧೨೩", "telugu"), "Hello కన్నడ 123 ౧౨౩")
        self.assertEqual(t("123", "kannada", digits=True), "೧೨೩")
        self.assertEqual(t("ಎರಡು", "devanagari"), "ऎरडु")           # short e kept
        self.assertEqual(t("ಎರಡು", "tamil"), "எரடு")
        with self.assertRaises(ValueError):
            t("x", "klingon")

    def test_round_trips(self):
        from sharadareader.translit import SCRIPTS, transliterate as t
        text = "भारत देश महान् है। कृष्ण ज्ञान श्री"
        for key in ("kannada", "telugu", "gujarati", "iast", "hk", "itrans", "slp1", "iso"):
            there = t(text, key)
            back = t(there, "devanagari", "auto" if key in SCRIPTS else key)
            self.assertEqual(back, text, key)

    def test_retroflex_l_and_vocalic_l(self):
        from sharadareader.translit import transliterate
        for scheme, text, want in (("iast", "kaḷḷa haḷḷi tāḷme bāḷ", "ಕಳ್ಳ ಹಳ್ಳಿ ತಾಳ್ಮೇ ಬಾಳ್"),
                                   ("iast", "kḷpta ḷkāra", "ಕೢಪ್ತ ಌಕಾರ"),
                                   ("itrans", "haLLi kaLLa kLLipta LLikAra", "ಹಳ್ಳಿ ಕಳ್ಳ ಕೢಪ್ತ ಌಕಾರ")):
            self.assertEqual(transliterate(text, "kannada", scheme), want)
        for letter in "\u0904\u093a\u093b":           # no other script has them: kept, not lost
            self.assertIn(letter, transliterate("क" + letter, "kannada", "devanagari"))

    def test_letters_away_from_their_place(self):
        """Letters Unicode puts elsewhere than Devanagari's, and two vowels side by side."""
        from sharadareader.translit import transliterate as t
        self.assertEqual(t("ಕೞ", "devanagari"), "कऴ")             # U+0CDE, old Kannada
        self.assertEqual(t("ಕೞ", "iso"), "kaḻa")
        self.assertEqual(t("कऴ", "kannada"), "ಕೞ")
        self.assertEqual(t("ധൎമ്മം", "kannada"), "ಧರ್ಮ್ಮಂ")          # Malayalam dot reph
        self.assertEqual(t("ಅಂತೱಕರಣ", "devanagari"), "अंतःकरण")
        for word, iso in (("प्रउग", "pra:uga"), ("तितउ", "tita:u")):
            self.assertEqual(t(word, "iso"), iso)
            self.assertEqual(t(iso, "devanagari", "iso"), word)
        self.assertEqual(t("वै", "iso"), "vai")
        self.assertEqual(t("vai", "devanagari", "iso"), "वै")
        self.assertEqual(t("note: iti", "devanagari", "iso"), "नॊतॆ: इति")

    def test_blocks_keep_formatting(self):
        from sharadareader.translit import transliterate_blocks
        b = [Block(PARAGRAPH, "ಕನ್ನಡ ನಾಡು", runs=[["ಕನ್ನಡ ", BOLD], ["ನಾಡು", 0]]),
             Block(TABLE, rows=[["ಒಂದು", "2"]])]
        out = transliterate_blocks(b, "devanagari")
        self.assertEqual(out[0].runs, [["कन्नड ", BOLD], ["नाडु", 0]])
        self.assertEqual(out[1].rows, [["ऒंदु", "2"]])
        self.assertEqual(b[0].text, "ಕನ್ನಡ ನಾಡು")                    # the original stays


class ConvertTests(unittest.TestCase):
    def setUp(self):
        from sharadareader import convert
        self.convert = convert
        self.exe = convert.find_pandoc()
        if not self.exe:
            self.skipTest("pandoc is not installed")
        self.dir = TMP / "convert"
        self.dir.mkdir(exist_ok=True)

    def test_formats(self):
        c = self.convert
        tex = self.dir / "paper.tex"
        tex.write_text("\\documentclass{article}\\begin{document}\\section{Intro}\n"
                       "Hello \\textbf{world}.\n\\end{document}\n", "utf-8")
        docx, _ = c.convert(str(tex), "docx")
        self.assertEqual(docx.name, "paper.docx")
        rtf, _ = c.convert(str(tex), "rtf")
        self.assertTrue(rtf.read_text("latin-1").startswith("{\\rtf1"))
        txt, _ = c.convert(str(docx), "txt")
        self.assertIn("Hello world.", txt.read_text("utf-8"))
        rtf2, _ = c.convert(str(docx), "rtf")
        self.assertEqual(rtf2.name, "paper (2).rtf")                   # never over a file
        back, _ = c.convert(str(txt), "docx", str(self.dir / "from text.docx"))
        doc = importers.load_document(str(back), Config(TMP / "cv.json"))
        self.assertIn("Hello world.", doc.ensure_page(0).text())

    def test_text_and_transliteration(self):
        c = self.convert
        src = self.dir / "kannada.txt"
        src.write_bytes("ಕನ್ನಡ ನಾಡು\nಎರಡನೇ ಸಾಲು\n\n<b> & co\n".encode("utf-8"))
        out, _ = c.convert(str(src), "txt", str(self.dir / "deva.txt"),
                           translit_to="devanagari")
        self.assertEqual(out.read_bytes().decode("utf-8").split("\r\n")[:4],
                         ["कन्नड नाडु", "ऎरडने सालु", "", "<b> & co"])
        html, _ = c.convert(str(src), "html")
        self.assertIn("ಕನ್ನಡ", html.read_text("utf-8"))
        rtf, _ = c.convert(str(src), "rtf")                 # a font with Indian letters
        data = rtf.read_text("latin-1")
        self.assertIn("Nirmala UI;", data)
        self.assertNotIn("\\b \\fs36 kannada", data)       # the file name is no title
        tex, _ = c.convert(str(src), "tex")                 # XeLaTeX: a font with the letters
        data = tex.read_text("utf-8")
        self.assertIn("ಕನ್ನಡ ನಾಡು", data)
        self.assertRegex(data, r"\\setmainfont\[[^]]*Script=Kannada[^]]*\]\{Nirmala UI\}")
        tex, _ = c.convert(str(src), "tex", str(self.dir / "deva.tex"), translit_to="devanagari")
        self.assertIn("Script=Devanagari", tex.read_text("utf-8"))
        plain = self.dir / "english.txt"
        plain.write_bytes(b"Only English\n")
        tex, _ = c.convert(str(plain), "tex")
        self.assertNotIn("Nirmala", tex.read_text("utf-8"))

    def test_errors(self):
        c = self.convert
        with self.assertRaises(c.ConvertError):
            c.convert(str(self.dir / "missing.docx"), "txt")
        bad = self.dir / "bad.xyz"
        bad.write_text("x")
        with self.assertRaises(c.ConvertError):
            c.convert(str(bad), "txt")
        with self.assertRaises(c.ConvertError):
            c.convert(str(bad), "nope")


class PandocReleaseTests(unittest.TestCase):
    def test_parse(self):
        from sharadareader import convert
        rel = convert.parse_pandoc_release({"tag_name": "3.6", "assets": [
            {"name": "pandoc-3.6-arm64-macOS.zip", "browser_download_url": "https://github.com/a"},
            {"name": "pandoc-3.6-windows-x86_64.msi", "browser_download_url": "https://github.com/b"},
            {"name": "pandoc-3.6-windows-x86_64.zip", "browser_download_url": "https://github.com/c",
             "size": 5, "digest": "sha256:ABC"}]})
        self.assertEqual((rel.url, rel.size, rel.sha256), ("https://github.com/c", 5, "abc"))
        with self.assertRaises(convert.ConvertError):
            convert.parse_pandoc_release({"tag_name": "3.6", "assets": []})

    def test_find(self):
        from sharadareader import convert
        exe = TMP / "fake" / convert.EXE
        exe.parent.mkdir(exist_ok=True)
        exe.write_text("")
        self.assertEqual(convert.find_pandoc(str(exe.parent)), exe)      # the chosen one first


class UpdateTests(unittest.TestCase):
    """sharadareader.updates: the latest GitHub release, compared with APP_VERSION."""

    RELEASE = {"tag_name": "v9.10.0", "name": "Sharada Reader 9.10.0", "body": "## What's new\r\n- More.",
               "html_url": "https://github.com/Computer-access/SharadaReader/releases/tag/v9.10.0",
               "assets": [{"name": "notes.txt", "browser_download_url": "https://example.org/n.txt"},
                          {"name": "SharadaReader-9.10.0-setup.exe", "size": 3,
                           "browser_download_url": "https://example.org/SharadaReader-9.10.0-setup.exe",
                           "digest": "sha256:" + __import__("hashlib").sha256(b"abc").hexdigest()}]}

    def test_versions(self):
        from sharadareader import updates
        self.assertEqual(updates.parse_version("v4.6.0"), (4, 6, 0))
        self.assertEqual(updates.parse_version("4.6"), (4, 6, 0))
        self.assertEqual(updates.parse_version("V4.10.1-beta"), (4, 10, 1))
        self.assertEqual(updates.parse_version("latest"), ())
        self.assertGreater(updates.parse_version("4.10.0"), updates.parse_version("4.9.9"))

    def test_release(self):
        from sharadareader import updates
        rel = updates.parse_release(self.RELEASE)
        self.assertEqual((rel.version, rel.setup_name, rel.setup_size),
                         ("9.10.0", "SharadaReader-9.10.0-setup.exe", 3))
        self.assertEqual(rel.notes, "## What's new\n- More.")
        self.assertTrue(rel.newer_than("4.5.0"))
        self.assertFalse(rel.newer_than("9.10.0"))
        bare = updates.parse_release({"tag_name": "v1.0.0"})
        self.assertEqual((bare.setup_url, bare.page), ("", updates.RELEASES_PAGE))
        with self.assertRaises(updates.UpdateError):
            updates.parse_release({"tag_name": "nightly"})

    def test_when_to_tell(self):
        from sharadareader import updates
        g = {"check_updates": False, "last_update_check": 0, "skip_update_version": ""}
        self.assertFalse(updates.is_due(g, now=10 ** 9))
        g["check_updates"] = True
        self.assertTrue(updates.is_due(g, now=10 ** 9))
        g["last_update_check"] = 10 ** 9 - 3600
        self.assertFalse(updates.is_due(g, now=10 ** 9), "at most once a day")
        g["last_update_check"] = 10 ** 9 + 3600
        self.assertTrue(updates.is_due(g, now=10 ** 9), "a clock set back does not stop it for good")
        rel = updates.parse_release(self.RELEASE)
        self.assertTrue(updates.worth_telling(rel, g, automatic=True))
        g["skip_update_version"] = "9.10.0"
        self.assertFalse(updates.worth_telling(rel, g, automatic=True))
        self.assertTrue(updates.worth_telling(rel, g, automatic=False), "asking always tells")
        old = updates.parse_release({"tag_name": "v0.1.0"})
        self.assertFalse(updates.worth_telling(old, g, automatic=False))

    def test_download(self):
        import http.server
        import threading
        from sharadareader import updates

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = {"/good.exe": b"abc", "/bad.exe": b"abd", "/short.exe": b"ab"}[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        folder = TMP / "updates"
        folder.mkdir(exist_ok=True)
        try:
            rel = updates.parse_release(self.RELEASE)
            rel.setup_url = base + "/good.exe"
            seen = []
            path = updates.download_setup(rel, lambda d, t: seen.append((d, t)), folder=folder)
            self.assertEqual((path.name, path.read_bytes(), seen[-1]),
                             ("SharadaReader-9.10.0-setup.exe", b"abc", (3, 3)))
            path.unlink()
            for name in ("/bad.exe", "/short.exe"):        # wrong SHA-256, too short
                rel.setup_url = base + name
                with self.assertRaises(updates.UpdateError, msg=name):
                    updates.download_setup(rel, folder=folder)
            stop = threading.Event()
            stop.set()
            rel.setup_url = base + "/good.exe"
            with self.assertRaises(updates.UpdateCancelled):
                updates.download_setup(rel, cancel=stop, folder=folder)
            self.assertEqual(list(folder.iterdir()), [], "nothing half downloaded is left")
        finally:
            server.shutdown()
            server.server_close()


class OnlineEngineTests(unittest.TestCase):
    """Gemini and Sarvam AI without a network: urlopen is replaced by a fake server."""

    def setUp(self):
        self.cfg = Config(TMP / "online.json")

    def _fake(self, replies):
        import io
        import json
        import urllib.request
        calls = []

        class Resp(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=0):
            calls.append(req)
            return Resp(json.dumps(replies.pop(0)).encode("utf-8"))

        old = urllib.request.urlopen
        urllib.request.urlopen = urlopen
        self.addCleanup(setattr, urllib.request, "urlopen", old)
        return calls

    def test_gemini(self):
        from sharadareader.ocr.cloud import GeminiEngine, set_key
        from PIL import Image
        self.assertFalse(GeminiEngine(self.cfg).check()[0])
        set_key(self.cfg, "gemini_api_key", "k123")
        self.assertTrue(GeminiEngine(self.cfg).check()[0])
        self.cfg["ocr"]["languages"] = ["kan"]
        gen = ["generateContent"]
        models = {"models": [
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": gen},
            {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": gen},
            {"name": "models/gemini-3.8-flash-lite", "supportedGenerationMethods": gen},
            {"name": "models/gemini-3.9-flash-preview-11-2026", "supportedGenerationMethods": gen},
            {"name": "models/gemini-3.8-pro", "supportedGenerationMethods": gen},
            {"name": "models/gemini-3.8-flash-tts", "supportedGenerationMethods": gen},
            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]}
        calls = self._fake([models,
                            {"candidates": [{"content": {"parts": [{"text": "```\nಕನ್ನಡ\n```"}]}}]}])
        text = GeminiEngine(self.cfg).recognize(Image.new("RGB", (50, 20), "white"))
        self.assertEqual(text, "ಕನ್ನಡ")
        self.assertIn("/models?pageSize", calls[0].full_url)
        # automatic: the newest stable Flash model (not lite, preview or tts)
        self.assertIn("gemini-3.8-flash:generateContent", calls[1].full_url)
        self.assertEqual(calls[1].get_header("X-goog-api-key"), "k123")
        self.assertIn(b"Kannada", calls[1].data)

    def test_busy_service_is_asked_again(self):
        """429 "too many requests" on a long book: wait and try again instead of losing pages."""
        import io
        import json
        import threading
        import urllib.error
        import urllib.request
        from sharadareader.ocr import cloud
        n = []

        class Resp(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=0):
            n.append(1)
            if len(n) < 3:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(
                    json.dumps({"error": {"message": "Quota exceeded. Please retry in 0.01s."}}).encode()))
            return Resp(b'{"ok": 1}')

        old = urllib.request.urlopen
        urllib.request.urlopen = urlopen
        self.addCleanup(setattr, urllib.request, "urlopen", old)
        req = urllib.request.Request("https://example.invalid/x")
        self.assertEqual(cloud._http(req, "Test", 5, threading.Event()), b'{"ok": 1}')
        self.assertEqual(len(n), 3)
        stop = threading.Event()
        stop.set()
        n.clear()
        from sharadareader.ocr.base import OcrCancelled
        with self.assertRaises(OcrCancelled):            # Stop works while waiting
            cloud._http(req, "Test", 5, stop)

    def test_gemini_retired_model(self):
        """A retired model (404) is replaced by the one Google names, and the page is read."""
        import io
        import json
        import urllib.error
        import urllib.request
        from sharadareader.ocr import cloud
        from PIL import Image
        cloud.set_key(self.cfg, "gemini_api_key", "k404")
        self.cfg["ocr"]["gemini_model"] = "gemini-2.5-flash"
        calls = []
        msg = ("This model models/gemini-2.5-flash is no longer available to new users. Please "
               "update your code to use models/gemini-3.8-flash for the latest features.")

        class Resp(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=0):
            calls.append(req.full_url)
            if "gemini-2.5-flash" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(
                    json.dumps({"error": {"code": 404, "message": msg}}).encode()))
            return Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}).encode())

        old = urllib.request.urlopen
        urllib.request.urlopen = urlopen
        self.addCleanup(setattr, urllib.request, "urlopen", old)
        eng = cloud.GeminiEngine(self.cfg)
        self.assertEqual(eng.recognize(Image.new("RGB", (50, 20), "white")), "ok")
        self.assertIn("gemini-3.8-flash:generateContent", calls[-1])
        self.assertEqual(self.cfg["ocr"]["gemini_model"], "")          # back to automatic
        self.assertEqual(cloud._suggested_model(msg), "gemini-3.8-flash")

    def test_sarvam(self):
        from sharadareader.ocr.cloud import SarvamEngine, sarvam_language, set_key
        from PIL import Image
        self.cfg["ocr"]["languages"] = ["san", "eng"]
        self.assertEqual(sarvam_language(self.cfg), "sa-IN")
        self.cfg["ocr"]["languages"] = ["ori"]
        self.assertEqual(sarvam_language(self.cfg), "od-IN")
        self.cfg["ocr"]["languages"] = ["auto"]
        self.assertEqual(sarvam_language(self.cfg), "")
        set_key(self.cfg, "sarvam_api_key", "s1")
        calls = self._fake([
            {"job_id": "j1", "status": "pending"},
            {"job_id": "j1", "status": "completed"},
            {"blocks": [{"block_id": 2, "reading_order": 2, "text": "<table><tr><td>a</td><td>b</td></tr></table>"},
                        {"block_id": 1, "reading_order": 1, "text": "ಮೊದಲು"}]}])
        eng = SarvamEngine(self.cfg)
        import threading
        eng.cancel = threading.Event()
        text = eng.recognize(Image.new("RGB", (50, 20), "white"))
        self.assertEqual(text, "ಮೊದಲು\n\na\tb")
        self.assertTrue(calls[0].full_url.endswith("/doc-ai/v1/job/parse"))
        self.assertEqual(calls[0].get_header("Api-subscription-key"), "s1")
        self.assertIn(b'name="output_format"', calls[0].data)
        self.assertTrue(calls[1].full_url.endswith("/job/j1/status"))

    def test_accuracy_presets(self):
        from sharadareader.ocr import job_config
        self.cfg["ocr"]["dpi"] = 200
        rec = job_config(self.cfg)["ocr"]
        self.assertTrue(rec["retry_low_confidence"])
        self.assertEqual(rec["dpi"], 300)
        self.cfg["ocr"]["accuracy"] = "fast"
        self.assertEqual(job_config(self.cfg)["ocr"]["dpi"], 200)
        self.cfg["ocr"]["accuracy"] = "custom"
        self.cfg["ocr"]["binarize"] = True
        self.assertTrue(job_config(self.cfg)["ocr"]["binarize"])
        self.assertEqual(self.cfg["ocr"]["accuracy"], "custom")   # saved settings untouched


class LargeWordTests(unittest.TestCase):
    """A large Word file opens quickly: styles are looked up once, not with python-docx's
    para.style (which searches every style for every paragraph); opening can be stopped."""

    def _make(self, path, paragraphs=300):
        import docx
        from docx.enum.style import WD_STYLE_TYPE
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        d = docx.Document()
        d.add_paragraph("The title", style="Title")
        d.add_heading("Part two", 2)
        st = d.styles.add_style("Centred Body", WD_STYLE_TYPE.PARAGRAPH)
        st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        d.add_paragraph("centred by its style", style="Centred Body")
        d.add_paragraph("right", style="Centred Body").alignment = WD_ALIGN_PARAGRAPH.RIGHT
        d.add_paragraph("one", style="List Number")
        d.add_paragraph("dot", style="List Bullet")
        p = d.add_paragraph("unknown style")
        p._p.get_or_add_pPr().get_or_add_pStyle().val = "NoSuchStyle"
        for i in range(paragraphs):
            d.add_paragraph(f"Paragraph {i} " + KANNADA).add_run(" bold").bold = True
        d.save(str(path))
        return path

    def test_styles_without_para_style(self):
        from docx.text.paragraph import Paragraph
        path = self._make(TMP / "styles.docx", 20)
        calls = []
        prop = Paragraph.style
        Paragraph.style = property(lambda p: (calls.append(1), prop.fget(p))[1], prop.fset)
        try:
            blocks, _, _ = importers._docx_blocks(path)
        finally:
            Paragraph.style = prop
        self.assertEqual(calls, [], "python-docx's slow style lookup is not used")
        got = [(b.kind, b.text, b.level, b.align, b.flags) for b in blocks[:7]]
        self.assertEqual(got, [(HEADING, "The title", 1, "l", 0), (HEADING, "Part two", 2, "l", 0),
                               (PARAGRAPH, "centred by its style", 0, "c", 0),
                               (PARAGRAPH, "right", 0, "r", 0), (LIST_ITEM, "one", 0, "l", 8),
                               (LIST_ITEM, "dot", 0, "l", 0), (PARAGRAPH, "unknown style", 0, "l", 0)])

    def test_progress_and_stop(self):
        import threading
        path = self._make(TMP / "large.docx", 1000)
        seen = []
        doc = importers.load_document(str(path), Config(TMP / "lw.json"),
                                      progress=lambda d, t: seen.append((d, t)))
        self.assertGreater(len(seen), 3)
        self.assertTrue(all(t == seen[0][1] and d <= t for d, t in seen))
        self.assertIn("Paragraph 999", "\n".join(b.text for p in doc.pages for b in p.blocks))
        stop = threading.Event()
        stop.set()
        with self.assertRaises(importers.OpenCancelled):
            importers.load_document(str(path), Config(TMP / "lw.json"), cancel=stop)


class PerformanceTests(unittest.TestCase):
    def test_priority_and_cores(self):
        from sharadareader.ocr import base as B
        cores, gb = B.computer()
        self.assertGreaterEqual(cores, 1)
        rec_p, rec_t = B.recommended()
        self.assertIn(rec_p, ("low", "below_normal"))         # never "normal" by default
        self.assertTrue(1 <= rec_t < max(2, cores))              # a core stays free
        try:
            self.assertEqual(B.apply_performance({}), (rec_p, rec_t))
            self.assertEqual(B.apply_performance({"priority": "normal", "threads": 1}),
                             ("normal", 1))
            self.assertEqual(os.environ["OMP_THREAD_LIMIT"], "1")
            self.assertEqual(B.bg_flags() & 0x20, 0x20)          # NORMAL_PRIORITY_CLASS
            self.assertEqual(B.apply_performance({"priority": "low", "threads": 999})[1], cores)
            self.assertEqual(B.bg_flags() & 0x40, 0x40)          # IDLE_PRIORITY_CLASS
        finally:
            B.apply_performance({})


class SpeechTests(unittest.TestCase):
    def test_nvda_client_from_running_nvda(self):
        """The running NVDA's folder is searched before the copy shipped in lib."""
        from sharadareader import speech
        folder = speech.running_nvda_folder()
        cands = speech._Nvda.candidates()
        if folder is None:
            self.assertEqual(cands[0].parent.name, "lib")
        else:
            self.assertEqual(cands[0].parent, folder)
            self.assertTrue((folder / "nvda.exe").is_file())

    def test_nvda_errors_never_escape(self):
        """A failing NVDA controller call (NVDA restarted, invalid handle) is caught and the
        client is loaded again later."""
        from sharadareader.speech import _Nvda

        class Broken:
            def __getattr__(self, name):
                def fail(*a):
                    raise OSError(6, "The handle is invalid")
                return fail

        n = _Nvda()
        n.dll = Broken()
        n._load = lambda: None                   # no real client in this test
        self.assertFalse(n.running())
        self.assertIsNone(n.dll)
        self.assertFalse(n.speak("text", True))

    def test_no_inherited_stdin(self):
        """Programs started by Sharada Reader get no inherited stdin (a windowed exe has an
        invalid one: "The handle is invalid")."""
        import re as _re
        root = Path("sharadareader")
        for p in root.rglob("*.py"):
            src = p.read_text("utf-8")
            for m in _re.finditer(r"subprocess\.(run|Popen)\(", src):
                depth, i = 0, m.end() - 1
                while True:                             # the whole call, to its closing )
                    depth += {"(": 1, ")": -1}.get(src[i], 0)
                    if depth == 0:
                        break
                    i += 1
                self.assertIn("stdin=", src[m.start():i], f"{p}: {src[m.start():m.start() + 60]}")


class ImageTests(unittest.TestCase):
    def test_many_image_types_open(self):
        from PIL import Image
        cfg = Config(TMP / "images.json")
        img = Image.new("RGB", (120, 40), "white")
        for ext in (".bmp", ".gif", ".webp", ".tga", ".pcx", ".jp2", ".ppm", ".avif", ".ico"):
            path = TMP / f"pic{ext}"
            img.save(path)
            self.assertTrue(importers.is_supported(str(path)), ext)
            doc = importers.load_document(str(path), cfg)
            self.assertEqual(doc.kind, "image")
            self.assertIsNotNone(doc.render_image(0, 300))
            doc.close()

    def test_photo_preparation(self):
        from PIL import Image
        from sharadareader.importers import prepare_photo
        clear = Image.new("RGBA", (400, 100), (0, 0, 0, 0))      # transparent screenshot
        out = prepare_photo(clear, {"enlarge": True})
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.getpixel((5, 5)), (255, 255, 255))   # white, not black
        self.assertEqual(out.size, (1200, 300))                  # small image enlarged 3x
        self.assertEqual(prepare_photo(clear, {"enlarge": False}).size, (400, 100))

    def test_image_settings_and_rotation(self):
        from sharadareader.ocr import TesseractEngine, image_config, recognize_image
        cfg = Config(TMP / "images2.json")
        cfg["images"]["kind"] = "photo"
        view = image_config(cfg)
        self.assertEqual(view["ocr"]["psm"], 11)
        self.assertNotEqual(cfg["ocr"]["psm"], 11)               # saved settings untouched
        cfg["images"]["kind"] = "auto"
        eng = TesseractEngine(cfg)
        if not eng.exe():
            self.skipTest("Tesseract is not installed")
        page = OcrTests.text_image().rotate(90, expand=True, fillcolor="white")
        view = image_config(cfg)
        view["ocr"]["languages"] = ["eng"]
        text = " ".join(b.text for b in recognize_image(page, view, TesseractEngine(view)))
        self.assertIn("Sharada", text)                           # turned upright first


class CameraTests(unittest.TestCase):
    """File, Scan with camera, and the camera choice of Preferences, Images. A stand-in camera is
    used, so no real camera is needed (the real camera.ps1 is run only to check "no camera")."""

    @staticmethod
    def _page_photo(path, n):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (800, 1000), "white")
        ImageDraw.Draw(img).text((50, 50 + 20 * n), f"Page {n}", fill="black")
        img.save(path, "JPEG")

    def test_camera_list(self):
        from sharadareader import camera
        cams = camera.parse_list(["\\\\?\\USB#VID_046D#cam1\tHD Webcam C270\t\tTrue",
                                  "\\\\?\\DISPLAY#back\tRear Camera\tback\tTrue",
                                  "\\\\?\\x\tOld camera\t\tFalse", "ERROR\tsomething", ""])
        self.assertEqual([c.name for c in cams], ["HD Webcam C270", "Rear Camera", "Old camera"])
        self.assertEqual(cams[1].label, "Rear Camera (back)")
        self.assertFalse(cams[2].enabled)

    def test_pages_become_one_image_document(self):
        from sharadareader import camera
        photos = []
        for n in (1, 2, 3):
            path = TMP / f"cam-page-{n}.jpg"
            self._page_photo(path, n)
            photos.append(str(path))
        target = camera.save_pages(photos, str(TMP / "scans" / (camera.new_scan_name() + ".tif")))
        cfg = Config(TMP / "camera.json")
        doc = importers.load_document(target, cfg)
        try:
            self.assertEqual(doc.kind, "image")
            self.assertEqual(doc.page_count, 3)                  # one page per photo
            pages = [doc.ensure_page(i) for i in range(doc.page_count)]
            self.assertTrue(all(p.needs_ocr and p.has_image for p in pages))   # read with OCR
            self.assertIsNotNone(doc.render_image(2, 300))
        finally:
            doc.close()
        self.assertTrue(camera.new_scan_name().startswith("Camera scan "))
        self.assertTrue(str(camera.scans_folder(None)).endswith(os.path.join("Sharada Reader", "Camera scans")))
        cfg["images"]["camera_folder"] = str(TMP / "mine")
        self.assertEqual(camera.scans_folder(cfg), TMP / "mine")

    def test_no_camera_message(self):
        from sharadareader import camera
        if camera.list_cameras():
            self.skipTest("this computer has a camera; the no-camera message cannot be checked")
        with self.assertRaises(camera.CameraError) as err:
            camera.capture(str(TMP / "none.jpg"))
        self.assertEqual(err.exception.code, camera.NO_CAMERA)
        self.assertIn("No camera was found", str(err.exception))

    @staticmethod
    def desk_photo(page_box=(260, 120, 1020, 1100), desk=70, light=1.0, text=True, blur=0):
        """A made-up photo of a printed page lying on a desk."""
        from PIL import Image, ImageDraw, ImageFilter
        img = Image.new("L", (1280, 1200), desk)
        d = ImageDraw.Draw(img)
        d.rectangle(page_box, fill=235)
        if text:
            x0, y0, x1, y1 = page_box
            for y in range(y0 + 60, y1 - 60, 40):
                for x in range(x0 + 50, x1 - 80, 45):
                    d.rectangle((x, y, x + 30, y + 14), fill=30)
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(blur))
        if light != 1.0:
            img = img.point(lambda v: min(255, int(v * light)))
        return img.convert("RGB")

    def test_page_check(self):
        """Said in words: is the whole page in the picture, and sharp?"""
        from PIL import Image
        from sharadareader import camera
        cases = {
            "good": (self.desk_photo(), [], []),
            "cut left": (self.desk_photo(page_box=(-200, 120, 600, 1100)), ["cut"], ["left"]),
            "cut right, bottom": (self.desk_photo(page_box=(700, 400, 1500, 1500)), ["cut"], ["right", "bottom"]),
            "small": (self.desk_photo(page_box=(560, 500, 760, 760)), ["small"], []),
            "page fills the picture": (self.desk_photo(page_box=(-10, -10, 1290, 1210)), [], []),
            "text runs off": (self.desk_photo(page_box=(-300, -10, 1290, 1210)), ["cut"], ["left"]),
            "dark": (self.desk_photo(light=0.15), ["dark"], []),
            "blurred": (self.desk_photo(blur=6), ["blurred"], []),
            "blank": (self.desk_photo(text=False), ["no_text"], []),
            "no page": (Image.new("RGB", (1280, 1200), (70, 70, 70)), ["no_page"], []),
            "white desk": (self.desk_photo(desk=225), [], []),
        }
        for name, (img, problems, cut) in cases.items():
            r = camera.check_page(img)
            self.assertEqual((r.problems, r.cut), (problems, cut), name)
        msg = camera.check_page(cases["cut right, bottom"][0]).message()
        self.assertIn("cut off at the right and the bottom of the picture", msg)
        self.assertTrue(camera.check_page(cases["good"][0]).message().startswith("The whole page is visible"))

    def _fake_camera(self, cams, tests=None):
        """A stand-in camera. tests: the quick test photos it returns one after another."""
        from sharadareader import camera
        taken = []

        def capture(path, device_id="", settle_ms=0, max_width=0):
            if max_width:
                img = (tests or [self.desk_photo()]).pop(0) if tests and len(tests) > 1 else \
                    (tests[0] if tests else self.desk_photo())
                img.save(path, "JPEG")
                return path
            taken.append(device_id)
            self.desk_photo().save(path, "JPEG")
            return path
        saved = camera.list_cameras, camera.capture, camera.detect_turn
        camera.list_cameras, camera.capture = (lambda: list(cams)), capture
        camera.detect_turn = lambda path, config, read=None: 0     # the stand-in camera is upright
        self.addCleanup(lambda: (setattr(camera, "list_cameras", saved[0]), setattr(camera, "capture", saved[1]),
                                 setattr(camera, "detect_turn", saved[2])))
        return taken

    @staticmethod
    def _pump(until, seconds=10):
        import time
        import wx
        end = time.time() + seconds
        while time.time() < end and not until():
            wx.Yield()
            time.sleep(0.02)

    def test_camera_window(self):
        import wx
        from sharadareader import camera
        from sharadareader.dialogs import CameraScanDialog
        cams = [camera.Camera("front-id", "Front Camera", "front"), camera.Camera("back-id", "Rear Camera", "back")]
        taken = self._fake_camera(cams)
        app = wx.App(False)
        cfg = Config(TMP / "camwin.json")
        cfg["images"]["camera_folder"] = str(TMP / "camscans")
        cfg["images"]["camera_delay"] = 0
        said = []
        dlg = CameraScanDialog(None, cfg, said.append)
        ended = []
        dlg.EndModal = ended.append
        try:
            self._pump(lambda: dlg.capture_btn.IsEnabled())
            self.assertEqual(dlg.device_id, "back-id")            # automatic: the back camera
            self.assertIn("Rear Camera (back)", said[-1])
            self.assertFalse(dlg.finish_btn.IsEnabled())          # nothing to finish yet
            for n in (1, 2, 3):
                dlg.on_capture()
                self._pump(lambda: len(dlg.photos) == n and not dlg.busy)
            self.assertEqual(len(dlg.photos), 3)
            self.assertTrue(said[-1].startswith("Page 3 captured."), said[-1])
            dlg.on_remove()
            self.assertEqual(len(dlg.photos), 2)
            self.assertIn("Pages captured: 2.", dlg.status.GetLabel())
            dlg.on_finish()
            self.assertEqual(ended, [wx.ID_OK])
            self.assertTrue(dlg.result.endswith(".tif") and os.path.isfile(dlg.result))
            self.assertTrue(dlg.result.startswith(str(TMP / "camscans")))
            doc = importers.load_document(dlg.result, cfg)
            self.assertEqual(doc.page_count, 2)
            doc.close()
            self.assertFalse(dlg.work.exists())                   # the single photos are removed
            self.assertEqual(taken, ["back-id"] * 3)
        finally:
            dlg.Destroy()
        # the camera chosen in Preferences is used; one that is not connected falls back
        cfg["images"]["camera_id"] = "front-id"
        dlg = CameraScanDialog(None, cfg, said.append)
        dlg.EndModal = ended.append
        try:
            self._pump(lambda: dlg.capture_btn.IsEnabled())
            self.assertEqual(dlg.device_id, "front-id")
        finally:
            dlg.Destroy()
        cfg["images"]["camera_id"], cfg["images"]["camera_name"] = "gone-id", "Old Cam"
        dlg = CameraScanDialog(None, cfg, said.append)
        dlg.EndModal = ended.append
        try:
            self._pump(lambda: dlg.capture_btn.IsEnabled())
            self.assertEqual(dlg.device_id, "back-id")
            self.assertIn("Old Cam is not connected", said[-1])
        finally:
            dlg.Destroy()
        app.Destroy() if hasattr(app, "Destroy") else None

    def test_check_and_guide(self):
        import wx
        from sharadareader import camera
        from sharadareader.dialogs import CameraScanDialog
        cut = self.desk_photo(page_box=(-200, 120, 600, 1100))
        tests = [cut, cut, self.desk_photo(), self.desk_photo()]
        self._fake_camera([camera.Camera("c1", "Desk Camera")], tests)
        app = wx.App(False)
        cfg = Config(TMP / "guide.json")
        cfg["images"]["camera_folder"] = str(TMP / "guidescans")
        cfg["images"]["camera_delay"] = 0
        said = []
        dlg = CameraScanDialog(None, cfg, said.append)
        dlg.EndModal = lambda code: None
        dlg._tone = lambda good: None
        try:
            self._pump(lambda: dlg.capture_btn.IsEnabled())
            # Check the page (F5): the test photo is cut off at the left
            dlg.on_check()
            self._pump(lambda: not dlg.busy)
            self.assertIn("cut off at the left", said[-1])
            # Guide me: says the problem, then the page is in place twice: captured by itself
            dlg.on_guide()
            self.assertTrue(dlg.guiding)
            self._pump(lambda: len(dlg.photos) == 1 and not dlg.busy and not dlg.guiding, 30)
            self.assertEqual(len(dlg.photos), 1)
            self.assertTrue(any("cut off at the left" in s for s in said[-6:]), said)
            self.assertIn("The page is in place. Capturing.", said)
            self.assertTrue(said[-1].startswith("Page 1 captured."), said[-1])
            # Enter while guiding: guiding stops and the page is captured when the camera is free
            tests[:] = [cut]
            dlg.on_guide()
            self._pump(lambda: False, 0.5)
            dlg.on_capture()
            self._pump(lambda: len(dlg.photos) == 2 and not dlg.busy, 30)
            self.assertEqual(len(dlg.photos), 2)
            self.assertFalse(dlg.guiding)
            # without "Capture by itself" the page is only announced
            dlg.auto_capture.SetValue(False)
            tests[:] = [self.desk_photo()]
            dlg.on_guide()
            self._pump(lambda: not dlg.guiding and not dlg.busy, 30)
            self.assertEqual(len(dlg.photos), 2)
            self.assertIn("The page is in place. Press Enter to capture.", said)
            # Cancel while guiding closes once the camera is free
            tests[:] = [cut]
            dlg.on_guide()
            self._pump(lambda: False, 0.5)
            ended = []
            dlg.EndModal = ended.append
            saved = wx.MessageBox
            wx.MessageBox = lambda *a, **k: wx.YES           # yes, discard the pages
            try:
                dlg.on_cancel()
                self._pump(lambda: ended, 30)
            finally:
                wx.MessageBox = saved
            self.assertEqual(ended, [wx.ID_CANCEL])
        finally:
            dlg.Destroy()

    def test_turn_detection(self):
        """A camera that looks at the page from the reader's side gives upside-down photos."""
        from PIL import Image
        from sharadareader import camera
        upright = self.desk_photo()
        marker = Image.new("RGB", (40, 40), "red")

        def make(img):                                    # a red mark where the top left of the page is
            img = img.copy()
            img.paste(marker, (0, 0))
            return img
        seen = []

        def read(im):                                     # reads well only when the mark is top left
            seen.append(im.size)
            r, g, b = im.convert("RGB").getpixel((5, 5)) if im.mode != "L" else (im.getpixel((5, 5)),) * 3
            return 80.0 if r > 60 and g < 60 else 20.0
        # detect_turn works on a grey middle part: give it the mark in the grey picture too
        upside = camera.turn_image(make(upright), 180)
        grey_read = lambda im: 80.0 if im.getpixel((2, 2)) < 100 else 20.0   # noqa: E731
        base = Image.new("L", (900, 900), 255)
        base.paste(0, (0, 0, 450, 450))                   # dark corner = the top left of the page
        self.assertEqual(camera.detect_turn(base, None, read=grey_read), 0)
        self.assertEqual(camera.detect_turn(base.rotate(180), None, read=grey_read), 180)
        self.assertEqual(camera.detect_turn(base.rotate(90, expand=True), None, read=grey_read), 90)
        self.assertIsNone(camera.detect_turn(base, None, read=lambda im: 20.0))   # nothing reads well
        # turning a saved photo
        path = TMP / "turn.jpg"
        make(upright).save(path, "JPEG")
        camera.turn_file(str(path), 180)
        with Image.open(path) as img:
            r, g, b = img.getpixel((img.width - 5, img.height - 5))
        self.assertTrue(r > 150 and g < 100, (r, g, b))     # the mark is now bottom right
        del upside, read, seen

    def test_photos_turned_in_the_window(self):
        import wx
        from sharadareader import camera
        from sharadareader.dialogs import CameraScanDialog
        self._fake_camera([camera.Camera("kibo", "Kibo USB2.0 8M Camera")])
        saved = camera.detect_turn
        camera.detect_turn = lambda path, config, read=None: 180
        self.addCleanup(lambda: setattr(camera, "detect_turn", saved))
        turned = []
        saved_turn = camera.turn_file
        camera.turn_file = lambda path, deg: turned.append(deg) or saved_turn(path, deg)
        self.addCleanup(lambda: setattr(camera, "turn_file", saved_turn))
        app = wx.App(False)
        cfg = Config(TMP / "turnwin.json")
        cfg["images"]["camera_delay"] = 0
        said = []
        dlg = CameraScanDialog(None, cfg, said.append)
        dlg.EndModal = lambda code: None
        try:
            self._pump(lambda: dlg.capture_btn.IsEnabled())
            dlg.on_capture()                                  # Automatic: found with the first photo
            self._pump(lambda: len(dlg.photos) == 1 and not dlg.busy)
            self.assertIn("upside-down photos; they are turned", said[-1])
            self.assertEqual(cfg["images"]["camera_turns"], {"kibo": 180})
            camera.detect_turn = lambda *a, **k: self.fail("found again")
            dlg.on_capture()                                  # remembered: just turned
            self._pump(lambda: len(dlg.photos) == 2 and not dlg.busy)
            self.assertEqual(turned, [180, 180])
            self.assertNotIn("they are turned", said[-1])
            cfg["images"]["camera_turn"] = "0"                # Preferences: Do not turn
            dlg.on_capture()
            self._pump(lambda: len(dlg.photos) == 3 and not dlg.busy)
            self.assertEqual(turned[-1], 0)
        finally:
            dlg.Destroy()

    def test_no_camera_window_closes(self):
        import wx
        from sharadareader.dialogs import CameraScanDialog
        self._fake_camera([])
        app = wx.App(False)
        shown = []
        saved = wx.MessageBox
        wx.MessageBox = lambda msg, *a, **k: shown.append(msg) or wx.OK
        try:
            dlg = CameraScanDialog(None, Config(TMP / "nocam.json"), lambda m: None)
            ended = []
            dlg.EndModal = ended.append
            self._pump(lambda: ended)
            self.assertEqual(ended, [wx.ID_CANCEL])
            self.assertIn("No camera was found", shown[0])
            dlg.Destroy()
        finally:
            wx.MessageBox = saved

    def test_camera_in_preferences(self):
        import wx
        from sharadareader import camera
        from sharadareader.dialogs import PreferencesDialog
        self._fake_camera([camera.Camera("cam-a", "Desk Camera"), camera.Camera("cam-b", "Rear Camera", "back")])
        app = wx.App(False)
        cfg = Config(TMP / "camprefs.json")
        cfg["images"]["camera_id"], cfg["images"]["camera_name"] = "old-id", "Old Cam"
        # the voice stays on Automatic, and a chosen voice that is not there now stays chosen
        for chosen in ("", "Voice B", "Not installed"):
            cfg["speech"]["voice"] = chosen
            dlg = PreferencesDialog(None, cfg, ["Voice A", "Voice B"])
            self.assertTrue(dlg.voice.GetString(0).startswith("Automatic"))
            with mock.patch.object(dlg, "EndModal"):
                dlg.on_ok(None)
            dlg.Destroy()
            self.assertEqual(cfg["speech"]["voice"], chosen)
        cfg["speech"]["voice"] = ""
        dlg = PreferencesDialog(None, cfg, [])
        dlg.EndModal = lambda code: None
        try:
            self._pump(lambda: dlg.camera.GetCount() == 4)
            items = [dlg.camera.GetString(i) for i in range(dlg.camera.GetCount())]
            self.assertEqual(items[1:], ["Desk Camera", "Rear Camera (back)", "Old Cam (not connected)"])
            self.assertEqual(dlg.camera.GetSelection(), 3)        # the saved choice stays chosen
            dlg.camera.SetSelection(2)
            dlg.camera_delay.SetValue(4)
            dlg.updates.SetValue(True)
            dlg.on_ok(None)
            self.assertTrue(cfg["general"]["check_updates"])
            im = cfg["images"]
            self.assertEqual((im["camera_id"], im["camera_name"], im["camera_delay"]),
                             ("cam-b", "Rear Camera (back)", 4))
            self.assertEqual(im["camera_folder"], "")             # the default folder is not stored
        finally:
            dlg.Destroy()


class MsixTests(unittest.TestCase):
    """The Microsoft Store package: its folder, package description and icons (made from a stand-in
    program folder; makeappx is not needed), and the program's behaviour inside a package."""

    def _make(self, env=None):
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_msix", Path("installer") / "msix" / "make_msix.py")
        mm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mm)
        dist = TMP / "msix-dist"
        (dist / "_internal").mkdir(parents=True, exist_ok=True)
        (dist / "SharadaReader.exe").write_bytes(b"MZ")
        # as python-docx installs itself: the template the program uses, and an unpacked copy whose
        # [Content_Types].xml made makeappx fail with 0x8007007b
        templates = dist / "_internal" / "docx" / "templates"
        (templates / "default-docx-template").mkdir(parents=True, exist_ok=True)
        (templates / "default-docx-template" / "[Content_Types].xml").write_text("<Types/>", "utf-8")
        (templates / "default.docx").write_bytes(b"PK")
        (dist / "_internal" / "other").mkdir(exist_ok=True)
        (dist / "_internal" / "other" / "[Content_Types].xml").write_text("<Types/>", "utf-8")
        layout = TMP / "msix-layout"
        saved = {k: os.environ.get(k) for k in ("MSIX_IDENTITY_NAME", "MSIX_PUBLISHER", "MSIX_PUBLISHER_DISPLAY_NAME")}
        try:
            for k in saved:
                os.environ.pop(k, None)
            os.environ.update(env or {})
            self.assertEqual(mm.main(["--dist", str(dist), "--layout", str(layout), "--layout-only"]), 0)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return mm, layout

    def test_reserved_names_left_out(self):
        _mm, layout = self._make()
        templates = layout / "_internal" / "docx" / "templates"
        self.assertTrue((templates / "default.docx").is_file(), "the template python-docx uses stays")
        self.assertFalse((templates / "default-docx-template").exists(), "the unused unpacked copy is left out")
        self.assertFalse((layout / "_internal" / "other" / "[Content_Types].xml").exists())
        self.assertEqual([p for p in layout.rglob("*") if p.name.lower() == "[content_types].xml"], [])
        self.assertTrue((layout / "AppxManifest.xml").is_file(), "the package's own manifest stays")

    def test_package_folder(self):
        from xml.etree import ElementTree
        from PIL import Image
        mm, layout = self._make({"MSIX_IDENTITY_NAME": "123Acme.SharadaReader",
                                 "MSIX_PUBLISHER": "CN=AAAA-BBBB", "MSIX_PUBLISHER_DISPLAY_NAME": "A & B"})
        ns = {"m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
              "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10"}
        root = ElementTree.parse(layout / "AppxManifest.xml").getroot()
        ident = root.find("m:Identity", ns)
        self.assertEqual((ident.get("Name"), ident.get("Publisher")), ("123Acme.SharadaReader", "CN=AAAA-BBBB"))
        self.assertRegex(ident.get("Version"), r"^\d+\.\d+\.\d+\.0$")
        self.assertEqual(root.find("m:Properties/m:PublisherDisplayName", ns).text, "A & B")
        app = root.find("m:Applications/m:Application", ns)
        self.assertEqual(app.get("Executable"), "SharadaReader.exe")
        types = [t.text for t in root.iter("{%s}FileType" % ns["uap"])]
        self.assertIn(".pdf", types)
        self.assertIn(".docx", types)
        self.assertIn(".png", types)
        caps = [c.get("Name") for c in root.iter() if c.tag.endswith("Capability")]
        self.assertEqual(sorted(caps), ["internetClient", "runFullTrust", "webcam"])
        for name, w, h in mm.ASSETS:
            with Image.open(layout / "Assets" / name) as img:
                self.assertEqual(img.size, (w, h), name)
        for f in ("SharadaReader.exe", "docs/user_manual.html", "LICENSE.txt", "samples/sample.pdf"):
            self.assertTrue((layout / f).is_file(), f)
        self.assertNotIn("{", (layout / "AppxManifest.xml").read_text("utf-8"))

    def test_test_identity_without_values(self):
        from xml.etree import ElementTree
        mm, layout = self._make()
        root = ElementTree.parse(layout / "AppxManifest.xml").getroot()
        ident = root.find("{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Identity")
        self.assertEqual(ident.get("Name"), mm.TEST_IDENTITY[0])

    def test_inside_a_package(self):
        from sharadareader import associations, config
        self.assertFalse(config.is_packaged())                  # tests do not run in a package
        saved = config._family
        local = TMP / "msix-local"
        roaming = TMP / "msix-roaming"
        env = {"LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
        old = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            config._family = "Acme.SharadaReader_abc123"
            self.assertTrue(config.is_packaged())
            self.assertFalse(associations.available())           # the package declares file types
            logs = roaming / "SharadaReader" / "logs"
            self.assertEqual(config.explorer_path(logs), logs)   # not written in the package yet
            hidden = local / "Packages" / "Acme.SharadaReader_abc123" / "LocalCache" / "Roaming" / "SharadaReader" / "logs"
            hidden.mkdir(parents=True)
            self.assertEqual(config.explorer_path(logs), hidden)  # Explorer is sent where it really is
            docs = TMP / "elsewhere"
            self.assertEqual(config.explorer_path(docs), docs)
        finally:
            config._family = saved
            for k, v in old.items():
                os.environ[k] = v if v is not None else ""


class ScreenAiTests(unittest.TestCase):
    """Chrome's own OCR library (only when Chrome has downloaded it)."""

    def test_protobuf_parsing(self):
        from sharadareader.ocr.screenai import lines_to_text, parse_annotation

        def field(n, payload: bytes) -> bytes:
            return bytes([n << 3 | 2, len(payload)]) + payload

        def line(text, y):
            box = bytes([8, 10, 16, y, 24, 100, 32, 20])          # x=10 y=y w=100 h=20
            return field(2, field(2, box) + field(3, text.encode()) + field(4, b"kn"))

        data = line("ಒಂದು", 10) + line("ಎರಡು", 32) + line("ಮೂರು", 90)
        lines = parse_annotation(data)
        self.assertEqual([l["text"] for l in lines], ["ಒಂದು", "ಎರಡು", "ಮೂರು"])
        self.assertEqual(lines[1]["y"], 32)
        self.assertEqual(lines_to_text(lines), "ಒಂದು\nಎರಡು\n\nಮೂರು")   # gap = paragraph

    def test_chrome_ocr_reads_indian_scripts(self):
        from sharadareader.ocr import ChromeOcrEngine, recognize_page
        from sharadareader.ocr.screenai import ScreenAi
        if not ScreenAi.available():
            self.skipTest("Chrome's OCR library is not on this computer")
        cfg = Config(TMP / "screenai.json")
        doc = importers.load_document(str(Path("samples") / "sample_indic.pdf"), cfg)
        eng = ChromeOcrEngine(cfg)
        try:
            text = " ".join(b.text for b in recognize_page(doc, 2, cfg, eng))
        finally:
            ScreenAi.stop()
        self.assertIn("ಕರ್ನಾಟಕವು", text)
        self.assertIn("ಒಂದು", text)
        self.assertEqual(eng.last_models, ["kan"])
        self.assertGreater(eng.last_confidence, 90)


class TrainingTests(unittest.TestCase):
    def test_lines_and_training(self):
        from sharadareader import config as C
        from sharadareader.ocr import TesseractEngine
        from sharadareader.ocr import training as T
        cfg = Config(TMP / "training.json")
        eng = TesseractEngine(cfg)
        if not eng.exe() or "kan" not in __import__("sharadareader.ocr.tesseract", fromlist=["x"]
                                                     ).installed_languages(eng.exe()):
            self.skipTest("Tesseract with Kannada is not installed")
        old = C._data_dir
        C._data_dir = TMP / "train_data"
        try:
            doc = importers.load_document(str(Path("samples") / "sample_indic.pdf"), cfg)
            lines = T.page_lines(eng, doc.render_image(2, 300), "kan")
            self.assertEqual(len(lines), 3)
            for _ in range(4):
                for im, text in lines:
                    T.save_sample("kan", im, text.replace("೦", "ಂ"))
            self.assertEqual(T.languages_with_samples(), {"kan": 12})
            out = T.train(eng.exe(), "kan", "quick")
            self.assertTrue(out.exists())
            self.assertEqual(T.trained_models(), ["kan"])
            T.delete_samples("kan")
            T.delete_trained("kan")
            self.assertEqual(T.trained_models(), [])
        finally:
            C._data_dir = old


class DataFolderTests(unittest.TestCase):
    def test_read_only_program_folder_uses_local_data(self):
        """Installed in C:\\Program Files: OCR downloads go to %LOCALAPPDATA%\\SharadaReader\\data."""
        from sharadareader import config as C
        old = (C._data_dir, os.environ.get("SHARADA_LOCAL_DATA"))
        os.environ["SHARADA_LOCAL_DATA"] = str(TMP / "local")
        try:
            C._data_dir = None
            orig = C._writable
            C._writable = lambda d: False if d == C.program_data_dir() else orig(d)
            try:
                self.assertEqual(C.portable_dir(), TMP / "local" / "SharadaReader" / "data")
                self.assertIn(C.program_data_dir(), C.data_dirs())   # still searched
            finally:
                C._writable = orig
        finally:
            C._data_dir = old[0]
            if old[1] is None:
                os.environ.pop("SHARADA_LOCAL_DATA", None)
            else:
                os.environ["SHARADA_LOCAL_DATA"] = old[1]


class RenameTests(unittest.TestCase):
    def test_old_settings_are_kept(self):
        from sharadareader import config as C
        base = TMP / "rename_home"
        for name, size in (("OduReader", 22), ("Pathaka", 18)):   # Pathaka is the newer one
            (base / name).mkdir(parents=True)
            (base / name / "config.json").write_text('{"view": {"font_size": %d}}' % size)
        old = os.environ["SHARADA_HOME"]
        os.environ["SHARADA_HOME"] = str(base)
        try:
            d = C.app_dir()
            self.assertEqual(d.name, "SharadaReader")
            self.assertEqual(Config(d / "config.json")["view"]["font_size"], 18)
        finally:
            os.environ["SHARADA_HOME"] = old
        self.assertEqual(C.APP_NAME, "Sharada Reader")


def _liblouis():
    from sharadareader import braille
    try:
        return braille.load()
    except braille.BrailleError:
        return None


@unittest.skipUnless(_liblouis(), "liblouis not found (build.cmd downloads it to data\\liblouis)")
class BrailleTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(TMP / "braille.json")

    def test_tables_listed(self):
        from sharadareader import braille
        names = dict(braille.list_tables())
        for t in ("en-ueb-g2.ctb", "kn.tbl", "sa.tbl", "hi.tbl", "ka-in-g1.utb"):
            self.assertIn(t, names)
        self.assertIn("Kannada", braille.table_label("kn.tbl"))

    def test_brf_file(self):
        """Duxbury-compatible BRF: Braille ASCII only, lines <= 40 cells, CR LF, 25 lines
        and a form feed per page, page numbers, print page change line."""
        pages = [sample_blocks()[:5], sample_blocks()[5:] * 12]
        path = str(TMP / "out.brf")
        exporters.export(pages, path, "brf", "Report", self.cfg, ["1", "2"])
        data = Path(path).read_bytes()
        self.assertTrue(all(b in (10, 12, 13) or 0x20 <= b <= 0x5F for b in data))
        brl_pages = data.split(b"\f")
        self.assertEqual(brl_pages[-1], b"")
        self.assertGreater(len(brl_pages), 2)
        for pg in brl_pages[:-1]:
            lines = pg.split(b"\r\n")
            self.assertEqual(lines[-1], b"")
            self.assertLessEqual(len(lines) - 1, 25)
            self.assertTrue(all(len(line) <= 40 for line in lines))
            self.assertNotIn(b"\n", pg.replace(b"\r\n", b""))
        first = brl_pages[0].split(b"\r\n")
        self.assertTrue(first[0].startswith(b" " * 10 + b",ANNUAL ,REPORT  "))   # centred
        self.assertTrue(first[0].endswith(b"#A"))                   # print page 1, top right
        self.assertTrue(first[24].endswith(b"#A"))                  # braille page 1, bottom right
        self.assertIn(b"-" * 20, data)                              # print page change line
        self.assertIn(b"K@NN$", data)                               # Kannada in Bharati braille

    def test_unicode_and_single_table(self):
        from sharadareader import braille
        cfg = dict(self.cfg["braille"], mode="single", single_table="en-ueb-g1.ctb",
                   output="unicode", height=0)
        out = braille.convert([[Block(PARAGRAPH, "Hello 12")]], cfg).decode("utf-8")
        self.assertEqual(out, "⠀⠀⠠⠓⠑⠇⠇⠕⠀⠼⠁⠃\r\n")
        self.assertEqual(braille.translate("ಕನ್ನಡ", dict(self.cfg["braille"])), "⠅⠈⠝⠝⠫")
        # Sanskrit Devanagari is chosen from the text ("auto")
        sa = braille.resolve_tables(dict(self.cfg["braille"]), "रामः वनं गच्छति इति")
        self.assertEqual(sa["table.Devanagari"], "sa.tbl")

    def test_spaces_between_words_kept(self):
        """Words stay apart even with a table that has no rule for a space (IPA.utb), and
        tabs and no-break spaces are spaces too."""
        from sharadareader import braille
        if not (braille.tables_dir() / "IPA.utb").is_file():
            self.skipTest("IPA.utb not in this liblouis")
        cfg = dict(self.cfg["braille"], mode="single", single_table="IPA.utb", height=0)
        cfg.pop("main", None)
        out = braille.convert([[Block(PARAGRAPH, "abc def\tghi jkl")]], cfg).decode("ascii")
        self.assertEqual(out.split(), ["ABC", "DEF", "GHI", "JKL"])
        std = dict(self.cfg["braille"], height=0)
        out = braille.convert([[Block(PARAGRAPH, "ಎಲ್ಲ ಪದಗಳು\tಬೇರೆ ಬೇರೆ")]], std).decode("ascii")
        self.assertEqual(len(out.split()), 4)

    def test_no_space_before_danda(self):
        """Braille setting "No space before a danda": the space before । and ॥ is left out
        (on by default); off, the text is translated as it is."""
        from sharadareader import braille
        text = "रामः । सीता ॥ १ ॥"
        self.assertEqual(braille._prepare(text, True), "रामः। सीता॥ १॥")
        self.assertEqual(braille._prepare(text, False), text)
        self.assertEqual(braille._prepare("ಕನ್ನಡ\n।", True), "ಕನ್ನಡ\n।")   # a line break stays
        self.assertTrue(self.cfg["braille"]["no_space_before_danda"])
        on = dict(self.cfg["braille"], height=0)
        off = dict(on, no_space_before_danda=False)
        self.assertEqual(braille.translate(text, on), braille.translate("रामः। सीता॥ १॥", off))
        self.assertNotEqual(braille.translate(text, on), braille.translate(text, off))

    def test_breaks_shown_in_braille(self):
        """A new line, a new paragraph, a section break and a page break can be told apart."""
        from sharadareader import braille
        from sharadareader.document import PAGE_BREAK
        cfg = dict(self.cfg["braille"], main="eng1", height=0)
        long1 = "First paragraph that is long enough to need two braille lines here."
        long2 = "Second paragraph on the next line, also longer than one braille line."
        page1 = [Block(PARAGRAPH, long1 + "\n" + long2),
                 Block(PARAGRAPH, "After one blank line."),
                 Block(PARAGRAPH, "After two blank lines.\n* * *\nAfter the stars.")]
        page1[1].gap, page1[2].gap = 1, 2
        verse = Block(PARAGRAPH, "Short line one\nShort line two")
        out = braille.convert([page1, [verse]], cfg, ["1", "2"]).decode("ascii").split("\r\n")
        starts = [ln for ln in out if ln.startswith("  ,")]
        self.assertEqual(len(starts), 5)              # every prose line is its own paragraph
        self.assertTrue(starts[1].startswith("  ,SECOND"))
        i = out.index(next(ln for ln in out if "TWO BLANK" in ln))
        self.assertEqual(out[i - 1], "")              # more blank lines than usual: a section
        stars = next(ln for ln in out if '"9' in ln)
        self.assertTrue(stars.startswith(" " * 10))   # the separator line is centred
        self.assertNotIn("", out[:out.index(next(ln for ln in out if "ONE BLANK" in ln))])
        self.assertTrue(any(ln.startswith("-" * 20) for ln in out))     # print page change
        self.assertIn(",SHORT LINE ONE", out)         # verse: each line in cell 1
        # parts of a long text (virtual pages) are not print pages
        blocks = braille.braille_blocks([page1, [verse]], ["1", None], cfg)
        self.assertNotIn(PAGE_BREAK, [b.kind for b in blocks])
        # a new braille page at each print page, when chosen
        cfg = dict(self.cfg["braille"], main="eng1", print_pages="page")
        data = braille.convert([[Block(PARAGRAPH, "One")], [Block(PARAGRAPH, "Two")]], cfg,
                               ["1", "2"])
        self.assertEqual(data.count(b"\f"), 2)
        self.assertNotIn(b"---", data)

    def test_print_labels(self):
        from sharadareader import braille
        from sharadareader.document import Page
        pages = [Page(blocks=[]), Page(blocks=[], cont=True), Page(blocks=[]), Page(blocks=[], label="iv")]
        self.assertEqual(braille.print_labels(pages, [0, 1, 2, 3]), ["1", None, "2", "iv"])
        self.assertEqual(braille.print_labels(pages, [1]), ["1"])

    def test_kannada_vowel_signs_in_two_parts(self):
        """ಕೇ typed as ಕ + ೆ + length mark gives the same braille as the one-character sign."""
        import unicodedata
        from sharadareader import braille
        cfg = dict(self.cfg["braille"], main="kan", height=0, output="unicode")
        word = "ಕೇಳಿ ಕೊಡು ಕೋಟೆ ಕೈ ಕೀರ್ತಿ"
        two_parts = unicodedata.normalize("NFD", word)
        self.assertNotEqual(two_parts, word)
        self.assertEqual(braille.convert([[Block(PARAGRAPH, two_parts)]], cfg),
                         braille.convert([[Block(PARAGRAPH, word)]], cfg))
        self.assertEqual(braille.translate(two_parts, cfg), braille.translate(word, cfg))

    def test_own_liblouis_only(self):
        """liblouis comes with Sharada Reader; NVDA's copy is never used."""
        from sharadareader import braille
        self.assertFalse(any("NVDA" in str(dll) for dll, _ in braille.candidates()))

    def test_quick_braille(self):
        from sharadareader import braille
        base = dict(self.cfg["braille"], height=0)
        cfg = braille.quick_config(base, "san")
        self.assertEqual(cfg["tables"]["Devanagari"], "sa.tbl")
        self.assertEqual(base.get("tables"), {})                    # saved settings unchanged
        self.assertEqual(braille.quick_config(base, "auto"), base)
        path = str(TMP / "quick.brf")
        exporters.export([[Block(PARAGRAPH, "The " + KANNADA)]], path, "brf", "q", self.cfg,
                         braille_cfg=braille.quick_config(base, "eng1"))
        self.assertEqual(Path(path).read_bytes(), b"  ,THE K@NN$\r\n")   # grade 1: "the" spelt

    def test_main_table_setting(self):
        from sharadareader import braille
        b = dict(self.cfg["braille"])
        self.assertEqual(braille.main_table(b), "auto")
        self.assertEqual(braille.main_table(dict(b, mode="single", single_table="x.ctb")), "x.ctb")
        eff = braille.effective_config(dict(b, main="san"))
        self.assertEqual((eff["mode"], eff["tables"]["Devanagari"]), ("auto", "sa.tbl"))
        eff = braille.effective_config(dict(b, main="en-us-g2.ctb"))
        self.assertEqual((eff["mode"], eff["single_table"]), ("single", "en-us-g2.ctb"))
        keys = [k for k, _ in braille.main_choices()]
        self.assertEqual(keys[:2], ["auto", "san"])
        self.assertIn("kn.tbl", keys)

    def test_bad_table(self):
        from sharadareader import braille
        cfg = dict(self.cfg["braille"], mode="single", single_table="nothing.ctb")
        with self.assertRaises(braille.BrailleError):
            braille.convert([[Block(PARAGRAPH, "x")]], cfg)


@unittest.skipIf(os.environ.get("SHARADA_SKIP_GUI"), "GUI test disabled")
class RichTextTests(unittest.TestCase):
    """Inline formatting (bold / italic words) and numbered lists survive opening and saving."""

    def setUp(self):
        self.cfg = Config(TMP / "rich.json")

    def _doc(self):
        from sharadareader.document import NUMBERED
        para = Block(PARAGRAPH, "Normal and bold words and italic end.")
        para.runs = [["Normal and ", 0], ["bold words", BOLD], [" and ", 0], ["italic", ITALIC],
                     [" end.", 0]]
        return [[Block(HEADING, "Title", 1), para,
                 Block(LIST_ITEM, "first", 0, "l", NUMBERED),
                 Block(LIST_ITEM, "second", 0, "l", NUMBERED), Block(LIST_ITEM, "dot")]]

    def test_round_trip_word_html_markdown(self):
        from sharadareader.document import NUMBERED
        want = self._doc()[0]
        for fmt in ("docx", "html", "md"):
            path = str(TMP / f"rich.{fmt}")
            exporters.export(self._doc(), path, fmt, "T", self.cfg)
            got = importers.load_document(path, self.cfg).pages[0].blocks
            self.assertEqual([(b.kind, b.text, b.runs, b.flags & NUMBERED) for b in got],
                             [(b.kind, b.text, b.runs, b.flags & NUMBERED) for b in want], fmt)
        md = (TMP / "rich.md").read_text("utf-8")
        self.assertIn("Normal and **bold words** and *italic* end.", md)
        self.assertIn("1. first\n2. second\n- dot", md)

    def test_runs_follow_the_text(self):
        from sharadareader.document import make_runs
        b = self._doc()[0][1]
        self.assertIsNotNone(b.valid_runs())
        b.set_text("changed")                     # e.g. replace all: the runs no longer fit
        self.assertIsNone(b.runs)
        text, runs, whole = make_runs([("  a  ", BOLD), (" b\n c ", 0)])
        self.assertEqual(text, "a b\nc")
        self.assertEqual(runs, [["a ", BOLD], ["b\nc", 0]])
        self.assertEqual(make_runs([("x", ITALIC), (" y", ITALIC)])[1:], (None, ITALIC))

    def test_html_inline_and_document_view_html(self):
        from sharadareader.richhtml import blocks_to_html
        blocks, _ = importers.html_to_blocks(
            "<h2>Head</h2><p>One <b>two</b> <span style='font-style: italic'>three</span></p>"
            "<ol><li>a</li><li>b</li></ol><ul><li>c</li></ul>")
        self.assertEqual(blocks[1].runs, [["One ", 0], ["two", BOLD], [" ", 0], ["three", ITALIC]])
        html = blocks_to_html(blocks)
        self.assertIn("<h2>Head</h2>", html)
        self.assertIn("<p>One <b>two</b> <i>three</i></p>", html)
        self.assertIn("<ol><li>a</li><li>b</li></ol><ul><li>c</li></ul>", html)
        self.assertNotIn("\n", html)            # no stray text between elements

    def test_shortcut_names(self):
        from sharadareader.docview import blocks_from_json, canonical_key
        self.assertEqual(canonical_key("Ctrl+PgDn"), "Ctrl+PgDn")
        self.assertEqual(canonical_key("ctrl+alt+shift+h"), "Ctrl+Alt+Shift+H")
        self.assertEqual(canonical_key("Shift+Ctrl+="), "Ctrl+Shift+=")
        self.assertEqual(canonical_key("Alt+Enter"), "Alt+Enter")
        self.assertEqual(canonical_key("f3"), "F3")
        blocks = blocks_from_json([
            {"k": "H", "lv": 2, "p": [["Bold ", 1], ["head", 1]]},
            {"k": "P", "p": [[" x  y\t", 0], ["z", 2]], "al": "c"},
            {"k": "L", "fl": 8, "p": [["item", 0]]},
            {"k": "T", "rows": [["a", "b"]]}, {"k": "B"}])
        self.assertEqual((blocks[0].kind, blocks[0].level, blocks[0].runs), (HEADING, 2, None))
        self.assertEqual((blocks[1].text, blocks[1].align), ("x  y\tz", "c"))
        self.assertEqual(blocks[1].runs, [["x  y\t", 0], ["z", ITALIC]])
        self.assertEqual(blocks[2].flags, 8)
        self.assertEqual(blocks[3].rows, [["a", "b"]])
        self.assertEqual(len(blocks), 4)          # a page break at the end is dropped


class FootnoteTests(unittest.TestCase):
    """Footnotes are found in Word, HTML, Markdown and PDF files and survive saving."""
    WANT = {"1": "Dandaka forest, south of the Vindhyas.", "2": "As promised to Kaikeyi."}

    def setUp(self):
        import footnote_samples
        self.fs = footnote_samples
        self.cfg = Config(TMP / "notes.json")

    def _texts(self, doc):
        return [b.text for b in doc.ensure_page(0).blocks]

    def test_word_footnotes_and_endnotes(self):
        doc = importers.load_document(str(self.fs.make_docx(TMP / "fn.docx")), self.cfg)
        self.assertEqual(self._texts(doc), ["Notes test", "Rama went to the forest.[1]",
                                            "He lived there fourteen years.[2][i]"])
        self.assertEqual(doc.footnotes, {**self.WANT, "i": "Valmiki Ramayana."})
        self.assertEqual([n[2] for n in doc.all_notes()], ["1", "2", "i"])
        for fmt in ("docx", "html", "md"):              # saved and opened again: the same notes
            out = str(TMP / f"fn-out.{fmt}")
            exporters.export([p.blocks for p in doc.pages], out, fmt, "T", self.cfg,
                             notes=doc.footnotes)
            back = importers.load_document(out, self.cfg)
            self.assertEqual(back.footnotes, doc.footnotes, fmt)
            self.assertEqual(self._texts(back)[-2:], self._texts(doc)[-2:], fmt)
        md = (TMP / "fn-out.md").read_text("utf-8")
        self.assertIn("forest.[^1]", md)
        self.assertIn("[^i]: Valmiki Ramayana.", md)
        out = str(TMP / "fn-out.txt")
        exporters.export([p.blocks for p in doc.pages], out, "txt", "T", self.cfg,
                         notes=doc.footnotes)
        self.assertIn("[2] As promised to Kaikeyi.", Path(out).read_text("utf-8"))

    def test_html_and_markdown_footnotes(self):
        (TMP / "fn.html").write_text(self.fs.HTML, "utf-8")
        doc = importers.load_document(str(TMP / "fn.html"), self.cfg)
        self.assertEqual(doc.footnotes, self.WANT)
        self.assertIn("See also chapter 2.", self._texts(doc)[1])     # an ordinary link stays
        (TMP / "fn.md").write_text(self.fs.MARKDOWN, "utf-8")
        doc = importers.load_document(str(TMP / "fn.md"), self.cfg)
        self.assertEqual(doc.footnotes, {"1": self.WANT["1"],
                                         "2": "As promised to Kaikeyi, the second queen."})
        self.assertEqual(self._texts(doc)[-1], "He lived there fourteen years.[2]")

    def test_pdf_footnotes(self):
        doc = importers.load_document(str(self.fs.make_pdf(TMP / "fn.pdf")), self.cfg)
        text = "\n".join(self._texts(doc))
        self.assertIn("river.[1]", text)
        self.assertIn("river.[2]", text)
        self.assertNotIn("Dandaka", text)                # the notes are not in the body text
        self.assertEqual(doc.pages[0].notes, {"1": self.WANT["1"],
                                              "2": "As promised to Kaikeyi, the second queen."})
        doc.close()

    def test_no_false_footnotes(self):
        """Small text at the foot of a page without raised references is not a footnote."""
        import pymupdf
        pdf = pymupdf.open()
        page = pdf.new_page()
        for i in range(10):
            page.insert_text((72, 90 + 15 * i), f"Body line {i} with x2 and 3 apples.", fontsize=11)
        page.insert_text((72, 720), "1 Printed in India.", fontsize=8)
        pdf.save(str(TMP / "nofn.pdf"))
        pdf.close()
        doc = importers.load_document(str(TMP / "nofn.pdf"), self.cfg)
        doc.ensure_page(0)
        self.assertEqual(doc.pages[0].notes, {})
        self.assertIn("1 Printed in India.", "\n".join(self._texts(doc)))
        doc.close()


class EditorTests(unittest.TestCase):
    def test_editor_and_every_command(self):
        """The editor (Word files, tables, numbering, pages) and every menu command in every
        state, in a process of its own: tests/editor_check.py."""
        import subprocess
        r = subprocess.run([sys.executable, "-u", str(Path(__file__).with_name("editor_check.py"))],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=900, stdin=subprocess.DEVNULL)
        self.assertIn("ALL OK", r.stdout, r.stdout[-4000:] + r.stderr[-2000:])


class OpenedTextTests(unittest.TestCase):
    """Nothing of an opened file may be lost, and nothing may be shown as what it is not."""

    def setUp(self):
        self.cfg = Config(TMP / "opened.json")

    def _open(self, name, data):
        path = TMP / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        doc = importers.load_document(str(path), self.cfg)
        return [b for i in range(doc.page_count) for b in doc.ensure_page(i).blocks]

    def test_word_controls_changes_and_boxes(self):
        import docx
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        w = nsdecls("w")

        def run(text):
            return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
        d = docx.Document()
        d.add_paragraph("before")
        d.element.body.insert(1, parse_xml(
            f"<w:sdt {w}><w:sdtPr/><w:sdtContent><w:p>{run('contents list')}</w:p></w:sdtContent></w:sdt>"))
        p = d.add_paragraph("one")._p
        for xml in (f'<w:ins {w} w:id="1" w:author="a">{run(" added")}</w:ins>',
                    f'<w:del {w} w:id="2" w:author="a"><w:r><w:delText>gone</w:delText></w:r></w:del>',
                    f"<w:sdt {w}><w:sdtContent>{run(' field')}</w:sdtContent></w:sdt>",
                    f'<w:fldSimple {w} w:instr="SEQ Figure">{run(" 7")}</w:fldSimple>'):
            p.append(parse_xml(xml))
        box = (f'<w:r {w} xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
               "<mc:AlternateContent>"
               f"<mc:Choice><w:txbxContent><w:p>{run('in the box')}</w:p></w:txbxContent></mc:Choice>"
               f"<mc:Fallback><w:txbxContent><w:p>{run('in the box')}</w:p></w:txbxContent></mc:Fallback>"
               "</mc:AlternateContent></w:r>")
        d.add_paragraph("beside a box")._p.append(parse_xml(box))
        for text, xml in (("body level", f'<w:outlineLvl {w} w:val="9"/>'),
                          ("out of the list", f'<w:numPr {w}><w:ilvl w:val="0"/><w:numId w:val="0"/></w:numPr>')):
            d.add_paragraph(text)._p.get_or_add_pPr().append(parse_xml(xml))
        d.add_paragraph("indented only", style="List Paragraph")
        d.add_paragraph("a real item", style="List Bullet")
        path = TMP / "controls.docx"
        d.save(str(path))
        blocks = self._open("controls2.docx", path.read_bytes())
        self.assertEqual([(b.kind, b.text) for b in blocks], [
            (PARAGRAPH, "before"), (PARAGRAPH, "contents list"), (PARAGRAPH, "one added field 7"),
            (PARAGRAPH, "beside a box"), (PARAGRAPH, "in the box"), (PARAGRAPH, "body level"),
            (PARAGRAPH, "out of the list"), (PARAGRAPH, "indented only"), (LIST_ITEM, "a real item")])

    def test_control_characters_are_saved_nowhere(self):
        pages = [[Block(HEADING, "head\x01", 1), Block(PARAGRAPH, "soft\x02 line\vtwo \ud800\uffff ಕನ್ನಡ"),
                  Block(TABLE, rows=[["a\x07", "b"], ["c", "d"]])]]
        path = str(TMP / "control.docx")
        exporters.export(pages, path, "docx", "title\x03 " + "long " * 80, self.cfg, notes={"1": "note\x04"})
        blocks = importers.load_document(path, self.cfg).ensure_page(0).blocks
        self.assertEqual(blocks[0].text, "head")
        self.assertEqual(blocks[1].text, "soft line\ntwo  ಕನ್ನಡ")
        self.assertEqual(blocks[2].rows, [["a", "b"], ["c", "d"]])
        path = str(TMP / "control.txt")
        exporters.export([[Block(PARAGRAPH, "a\x02b")]], path, "txt", "", self.cfg)
        self.assertEqual(Path(path).read_text("utf-8").strip(), "ab")

    def test_text_encoding_without_the_letters(self):
        """Windows-1252 has no Kannada: the file is UTF-8 then, not a row of question marks."""
        old = self.cfg["export"].get("text_encoding")
        self.cfg["export"]["text_encoding"] = "cp1252"
        try:
            path = str(TMP / "enc.txt")
            exporters.export([[Block(PARAGRAPH, "ಕನ್ನಡ")]], path, "txt", "", self.cfg)
            self.assertEqual(Path(path).read_text("utf-8-sig").strip(), "ಕನ್ನಡ")
            exporters.export([[Block(PARAGRAPH, "café")]], path, "txt", "", self.cfg)
            self.assertEqual(Path(path).read_text("cp1252").strip(), "café")
        finally:
            self.cfg["export"]["text_encoding"] = old

    def test_html(self):
        blocks = self._open("wrap.html", "<p>One\n  line<br>\nnext</p><pre>a\n  b</pre>")
        self.assertEqual([b.text for b in blocks][0], "One line\nnext")
        self.assertTrue(blocks[1].text.startswith("a\n"))
        blocks = self._open("link.html", '<p>Go <a href="#top">up</p><p>Second</p>')
        self.assertEqual([b.text for b in blocks], ["Go up", "Second"])
        blocks = self._open("table.html", "<table><caption>Prices</caption><tr><th>A<th>B"
                            "<tr><td>x<table><tr><td>in</td><td>ner</td></tr></table>y</td><td>z</table><p>End")
        self.assertEqual(blocks[0].text, "Prices")
        self.assertEqual(blocks[1].rows, [["A", "B"], ["x in ner y", "z"]])
        self.assertEqual(blocks[2].text, "End")
        blocks = self._open("stray.html", '<a href="#a">one <a href="#b">two</a><table>loose<tr><td>cell</table>')
        self.assertEqual([b.plain() for b in blocks], ["one two", "loose", "cell"])
        blocks = self._open("open.html", "<table><tr><td>never closed")
        self.assertEqual(blocks[0].rows, [["never closed"]])
        # the captions Sharada Reader writes itself are not text: they would come back at every save
        path = str(TMP / "own.html")
        exporters.export([[Block(TABLE, rows=[["a", "b"], ["c", "d"]])]], path, "html", "", self.cfg)
        self.assertEqual([b.kind for b in importers.load_document(path, self.cfg).ensure_page(0).blocks], [TABLE])

    def test_markdown(self):
        text = "| a \\| b | c |\n| --- | --- |\n| 1 | 2 |\n\n```\n# no heading\n\n- x\n```\n\nafter\n"
        blocks = self._open("fence.md", text)
        self.assertEqual(blocks[0].rows, [["a | b", "c"], ["1", "2"]])
        self.assertEqual((blocks[1].kind, blocks[1].text), (PARAGRAPH, "```\n# no heading\n\n- x\n```"))
        self.assertEqual(blocks[2].text, "after")
        path = str(TMP / "fence2.md")
        exporters.export([blocks], path, "src-md", "", self.cfg, source={"newline": "\n"})
        self.assertEqual(Path(path).read_text("utf-8"), text)


class ReadAloudTests(unittest.TestCase):
    """The page turns of Read aloud (F5), without a window or a sound."""

    def _reader(self, texts, voice=""):
        from types import SimpleNamespace as N
        from sharadareader.app import ReadAloud
        spoken, chosen = [], []
        f = N(doc_mode=False, page_index=0, config={"speech": {"voice": voice, "highlight_reading": False}},
              ocr_thread=None, _ocr_working_on=None, _ocr_queue=[], said=[])
        f.doc = N(page_count=len(texts), pages=[N(needs_ocr=t is None, has_image=t is None) for t in texts])
        f.texts = texts
        f.view = N(value=lambda: f.texts[f.page_index] or "", caret=lambda: 0, set_caret=lambda i: None)
        f.view.placeholder = not texts[0]

        def go(index, announce=True):
            f.page_index = index
            f.view.placeholder = not f.texts[index]
        f.go_to_page, f.set_message, f._auto_ocr_on = go, f.said.append, lambda: True
        sapi = N(ok=True, speak=lambda t, interrupt=True: spoken.append(t), is_speaking=lambda: False,
                 stop=lambda: None, use_language=lambda lcid: chosen.append(lcid) or True)
        f.speaker = N(sapi=sapi, screen_reader=lambda: "NVDA", apply_settings=lambda: chosen.append(0))
        r = ReadAloud.__new__(ReadAloud)
        r.f, r.active, r.paused, r.turning, r.waiting = f, False, False, False, False
        r.queue, r.started = [], 0.0
        r.timer = N(Start=lambda ms: None, Stop=lambda: None)
        return r, f, spoken, chosen

    def test_voice_of_every_page(self):
        r, f, spoken, chosen = self._reader(["English text here.", "ಇದು ಕನ್ನಡ.", "More English."])
        r.start()
        for _ in range(4):
            r.started = -9
            r._tick(None)
        self.assertEqual([t.strip() for t in spoken], ["English text here.", "ಇದು ಕನ್ನಡ.", "More English."])
        self.assertEqual(chosen, [0, 0x44B, 0], "the voice follows the script of the page")
        self.assertFalse(r.active)

    def test_many_empty_pages(self):
        r, f, spoken, _ = self._reader(["Start."] + [""] * 3000 + ["End."])
        r.start()
        r.started = -9
        r._tick(None)
        self.assertEqual([t.strip() for t in spoken], ["Start.", "End."])

    def test_waits_for_recognition(self):
        """A scanned page that is still being recognised is waited for, not run past."""
        r, f, spoken, _ = self._reader(["First.", None, "Last."])
        f.ocr_thread = type("T", (), {"is_alive": lambda self: True})()
        r.start()
        r.started = -9
        r._tick(None)
        for _ in range(3):
            r._tick(None)
        self.assertEqual((f.page_index, len(spoken), r.active), (1, 1, True))
        f.texts[1], f.doc.pages[1].needs_ocr, f.view.placeholder = "Second.", False, False
        r._tick(None)
        self.assertEqual([t.strip() for t in spoken], ["First.", "Second."])
        # recognition that never comes: the page is passed over
        r, f, spoken, _ = self._reader(["First.", None, "Last."])
        r.start()
        for _ in range(2):
            r.started = -9
            r._tick(None)
        self.assertEqual([t.strip() for t in spoken], ["First.", "Last."])

    def test_automatic_goes_back_to_the_windows_voice(self):
        from types import SimpleNamespace as N
        from sharadareader.speech import Sapi
        s = Sapi.__new__(Sapi)
        s.voice, s.default = N(Voice="Kannada", Rate=0, Volume=0), "Windows"
        s.configure("", 0, 100)
        self.assertEqual(s.voice.Voice, "Windows")

    def test_replacement_groups(self):
        from sharadareader.app import MainFrame
        from sharadareader.dialogs import FindState
        f = MainFrame.__new__(MainFrame)
        f.find_state = FindState(text=r"(\w+)-(\w+)", replace=r"\2 \1", regex=True)
        self.assertEqual(f._replace_in_text("one-two, three-four"), ("two one, four three", 2))
        f.find_state.replace = r"\3"
        with self.assertRaises(ValueError):
            f._replace_in_text("one-two")


@unittest.skipUnless(os.environ.get("GITHUB_ACTIONS") or os.environ.get("MENU_TESTS"),
                     "presses real keys: set MENU_TESTS=1 to run it, and touch nothing meanwhile")
class ContextMenuTests(unittest.TestCase):
    def test_menus_of_the_applications_key(self):
        """Every menu opened with real keys and clicks: tests/context_menu_check.py."""
        import subprocess
        r = subprocess.run([sys.executable, "-u", str(Path(__file__).with_name("context_menu_check.py"))],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300, stdin=subprocess.DEVNULL)
        print(r.stdout)
        self.assertIn("ALL OK", r.stdout, r.stdout[-6000:] + r.stderr[-2000:])


class GuiSmokeTest(unittest.TestCase):
    def test_main_window(self):
        import wx
        from sharadareader.app import MainFrame
        app = wx.App(False)
        cfg = Config(TMP / "gui.json")
        cfg["general"]["auto_ocr_empty_pages"] = False
        cfg["general"]["page_chars"] = 300
        cfg["speech"]["use_screen_reader"] = False     # keep NVDA quiet during the test
        path = TMP / "gui.txt"
        body = "\n\n".join(f"CHAPTER {i}\n\nThis is paragraph {i} about reading. " * 1 +
                           "Some more words to fill the page here." for i in range(1, 9))
        path.write_text(body, "utf-8")
        frame = MainFrame(cfg)
        try:
            frame.open_path(str(path))
            self.assertIsNotNone(frame.doc)
            self.assertGreater(frame.doc.page_count, 1)
            self.assertIn("CHAPTER 1", frame.view.value())
            frame.next_element(HEADING)                  # moves to the next heading
            self.assertIn("CHAPTER", frame.block_at_caret().text)
            frame.go_to_page(1, announce=False)
            self.assertEqual(frame.page_index, 1)
            # page turns say the page number only
            said = []
            frame.speaker.announce = lambda msg, interrupt=True: said.append(msg)
            frame.go_to_page(2)
            frame.go_to_page(1)
            frame.go_to_page(0)
            frame.go_to_page(-1)
            self.assertTrue(said[0].startswith("Page 3 of"), said)      # only the result
            self.assertTrue(said[1].startswith("Page 2 of"), said)
            self.assertTrue(said[3].endswith(", first page"), said)
            # arrow keys across a page: the page number, then the line the caret is now on
            said.clear()
            frame.go_to_page(1, 0, read_line="first")
            ctrl = frame.view.ctrl
            first = ctrl.GetLineText(0).strip()
            self.assertEqual(said[0][:6], "Page 2")
            self.assertEqual(said[1], first or "blank", said)
            said.clear()
            frame.go_to_page(0, 10 ** 9, read_line="last")
            last_y = ctrl.GetNumberOfLines() - 1
            y = ctrl.PositionToXY(ctrl.GetInsertionPoint())[-1]
            self.assertEqual(y, last_y)                       # caret on the last line
            self.assertEqual(said[1], ctrl.GetLineText(last_y).strip() or "blank", said)
            frame.config["view"]["announce_page_changes"] = False
            said.clear()
            frame.go_to_page(1, 0, read_line="first")
            self.assertEqual(said, [first or "blank"])        # the line even without page names
            frame.config["view"]["announce_page_changes"] = True
            frame.go_to_page(1, announce=False)
            # NVDA gets announcements through lib\nvdaControllerClient64.dll
            if (Path("lib") / "nvdaControllerClient64.dll").exists():
                self.assertIsNotNone(frame.speaker._nvda.dll)
            # the arrow-key option lives in Preferences, not in the Navigate menu
            self.assertNotIn("Arrow keys turn pages automatically", frame._items)
            # progress windows: work runs in the background, Stop reaches it
            from sharadareader import dialogs as dialogs_mod
            self.assertEqual(dialogs_mod.run_with_progress(frame, "T", "Working",
                                                          lambda p, c: 42), 42)
            pw = dialogs_mod.ProgressWindow(frame, "T", "Working", lambda: stopped.append(1))
            stopped = []
            pw.update(5, 10, "half")
            pw._on_stop()
            pw._on_stop()                                       # once only
            self.assertEqual(stopped, [1])
            pw.Destroy()
            # a running Tesseract is killed at once by Stop
            from sharadareader.ocr.base import run_process, OcrCancelled as OC
            import threading as _th
            ev = _th.Event()
            _th.Timer(0.5, ev.set).start()
            t0 = __import__("time").monotonic()
            with self.assertRaises(OC):
                run_process(["powershell", "-NoProfile", "-Command", "Start-Sleep 20"], ev)
            self.assertLess(__import__("time").monotonic() - t0, 8)
            # toolbar and mouse wheel: scrolling on at the end of a page opens the next one
            self.assertTrue(frame.toolbar.GetToolsCount() > 10)
            here = frame.page_index

            class Wheel:
                def __init__(self, rot):
                    self.rot = rot

                def GetWheelRotation(self):
                    return self.rot

                def Skip(self):
                    pass

            frame._scroll_at_edge = lambda down: True       # as if the end of the page is shown
            frame._on_wheel(Wheel(-120))
            frame._on_wheel(Wheel(-120))
            for _ in range(5):
                wx.Yield()
            self.assertEqual(frame.page_index, here + 1)
            del frame._scroll_at_edge
            frame.go_to_page(here, announce=False)
            # the OCR commands have their own menu
            mb = frame.GetMenuBar()
            titles = [mb.GetMenuLabelText(i) for i in range(mb.GetMenuCount())]
            self.assertIn("OCR", titles)
            tools = mb.GetMenu(titles.index("Tools"))
            self.assertFalse(any("OCR" in it.GetItemLabelText() for it in tools.GetMenuItems()))
            # Enter like a word processor: lists continue, headings are followed by text
            from sharadareader.document import Block as B
            frame.view.render([B(LIST_ITEM, "one"), B(HEADING, "Title", 1)])
            frame.view.set_caret(len(frame.view.value().split("\n")[0]))
            self.assertEqual(frame.view.handle_enter(), "bullet")
            self.assertEqual(frame.view.handle_enter(), "List ended")      # empty item
            frame.view.set_caret(len(frame.view.value()))
            self.assertEqual(frame.view.handle_enter(), "Normal text")
            frame.view.ctrl.WriteText("body")
            kinds = [b.kind for b in frame.view.to_blocks()[0]]
            self.assertEqual(kinds, [LIST_ITEM, HEADING, PARAGRAPH])
            frame.view.render(frame.doc.pages[frame.page_index].blocks)   # back to the page
            # the next page is recognised in advance, without any message
            from sharadareader.ocr import TesseractEngine
            if TesseractEngine(cfg).exe():
                frame.doc.modified = False
                self.assertTrue(frame.close_document())
                cfg["general"]["auto_ocr_empty_pages"] = False
                frame.open_path(str(Path("samples") / "sample_indic.pdf"))
                frame._ocr_next_page()
                self.assertTrue(frame._ocr_quiet)
                import time as _t
                end = _t.time() + 120
                while frame.ocr_thread is not None and _t.time() < end:
                    wx.Yield()
                    _t.sleep(0.05)
                for _ in range(20):
                    wx.Yield()
                self.assertFalse(frame.doc.pages[1].needs_ocr)
                self.assertTrue(frame.doc.pages[0].needs_ocr)         # current page untouched
                frame.doc.modified = False
                self.assertTrue(frame.close_document())
                frame.open_path(str(path))
            frame.find_state.text = "paragraph 7"
            frame.find_next(False)
            a, b = frame.view.selection()
            self.assertEqual(frame.view.value()[a:b], "paragraph 7")
            # arrow keys turn pages at the page edges (continuous reading option)
            def key(code):
                ev = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                ev.SetKeyCode(code)
                return ev
            frame.go_to_page(0, announce=False)
            here = frame.page_index
            frame.view.set_caret(len(frame.view.value()))
            self.assertTrue(frame._arrow_page_turn(key(wx.WXK_DOWN)))
            self.assertEqual(frame.page_index, here + 1)
            frame.view.set_caret(0)
            self.assertTrue(frame._arrow_page_turn(key(wx.WXK_UP)))
            self.assertEqual(frame.page_index, here)
            cfg["general"]["arrow_page_turn"] = False
            frame.view.set_caret(len(frame.view.value()))
            self.assertFalse(frame._arrow_page_turn(key(wx.WXK_DOWN)))
            cfg["general"]["arrow_page_turn"] = True
            frame.view.set_caret(0)
            frame._heading(2)                             # format line as heading 2
            frame.sync_page()
            self.assertEqual(frame.doc.pages[frame.page_index].blocks[0].level, 2)
            # Ctrl+S writes an opened text file back into itself
            self.assertEqual(frame.doc.save_format, "src-txt")
            self.assertTrue(frame.save())
            self.assertFalse(frame.doc.modified)
            saved = path.read_text("utf-8")
            self.assertIn("CHAPTER 1", saved)
            self.assertNotIn("--- Page", saved)
            out = TMP / "gui_out.docx"
            self.assertTrue(frame._export(str(out), "docx", list(range(frame.doc.page_count))))
            self.assertTrue(out.exists())
            self.assertTrue(frame.close_document())
            # every dialog can be built (without showing it)
            from sharadareader import dialogs
            ocr_dlg = dialogs.OcrConfigDialog(frame, cfg)
            for langs in (["auto"], ["kan"], ["kan", "eng"], ["eng"], ["san", "hin", "eng"]):
                ocr_dlg._l_show(langs)
                self.assertEqual(ocr_dlg._chosen_langs(), langs)
            ocr_dlg.Destroy()
            dialogs.LanguagesDialog(frame, None, True).Destroy()
            from PIL import Image
            dialogs.TrainingLinesDialog(frame, [(Image.new("L", (300, 40), 255), "ಒಂದು")],
                                        "Kannada", lambda i, t: None, lambda *a: None).Destroy()
            for dlg in (dialogs.OcrConfigDialog(frame, cfg),
                        dialogs.PreferencesDialog(frame, cfg, ["Voice A"]),
                        dialogs.FindDialog(frame, dialogs.FindState(), True),
                        dialogs.WebSearchDialog(frame, cfg),
                        dialogs.FeedbackDialog(frame, cfg, str(TMP / "none.log")),
                        dialogs.OcrPagesDialog(frame, 5, 0, "Tesseract"),
                        dialogs.BrailleDialog(frame, cfg, 3),
                        dialogs.ElementsDialog(frame, lambda k, w: [("x", (0, 0))]),
                        dialogs.TextInfoDialog(frame, "Info", "text")):
                dlg.Destroy()
            from sharadareader import updates
            rel = updates.Release("9.9.9", "Sharada Reader 9.9.9", "- New things.", "https://example.org/r",
                                  "SharadaReader-9.9.9-setup.exe", "https://example.org/s.exe", 5 * 1048576)
            upd = dialogs.UpdateDialog(frame, rel, "4.5.0")
            self.assertTrue(upd.text.GetValue().startswith(
                "Sharada Reader 9.9.9 is available. You have version 4.5.0."))
            labels = [w.GetLabel() for w in upd.GetChildren() if isinstance(w, wx.Button)]
            self.assertIn("&Download and install (5 MB)", labels)
            upd.Destroy()
            self.assertIsNotNone(frame.GetMenuBar().FindMenuItem("Help", "Check for updates..."))
            # Save text to audio: the preview follows the choices; the DAISY book dialog
            book = [[Block(HEADING, "One", 1), Block(PARAGRAPH, "Text.")],
                    [Block(HEADING, "Two", 1), Block(PARAGRAPH, "More.")]]
            audio = dialogs.SpeechFileDialog(frame, cfg, False, 1, book, ["1", "2"], "Some words", "Book",
                                             str(TMP))
            self.assertTrue(audio.scope.IsItemEnabled(3), "the selected text can be read")
            audio.split.SetSelection(audio._splits.index("chapters"))
            audio.format.SetSelection(audio._formats.index("wav"))
            audio.pattern.SetValue("{n} - {title}")
            audio._update()
            self.assertIn("01 - One.wav", audio.preview.GetValue())
            self.assertIn("02 - Two.wav", audio.preview.GetValue())
            self.assertFalse(audio.every_pages.IsEnabled(), "only the fields of the split are on")
            self.assertTrue(audio._valid(audio._collect()))
            # the voices that need no key come first; a service without a key says so in the list
            from sharadareader import online_tts
            online = [online_tts.is_online(k) for k in audio._synths]
            self.assertEqual(online, sorted(online), "voices without a key first")
            self.assertEqual(audio._synths[0], "onecore")
            audio.notebook.SetSelection(1)
            audio.synth.SetSelection(audio._synths.index("elevenlabs"))
            audio._fill_voices()
            self.assertEqual(audio.synth.GetStringSelection(), "ElevenLabs (online), API key not configured")
            self.assertTrue(audio.configure.IsEnabled())
            # one Tab from the list lands on the Configure button
            after = audio.synth.GetNextSibling()
            while not (after.IsEnabled() and after.AcceptsFocusFromKeyboard()):
                after = after.GetNextSibling()
            self.assertIs(after, audio.configure)
            self.assertEqual(after.GetLabelText(), "Configure API key...")
            # the window: the key field first; Enter (OK) tests, saves encrypted, loads the voices
            asked = []

            def check_key(provider, key, region="", model="", cancel=None):
                asked.append((provider, key, region, model))
                if key == "bad":
                    raise online_tts.OnlineTtsError("ElevenLabs error 401: Invalid API key")
                return [online_tts.OnlineVoice("v1", "Asha (female)", "kn")]

            real_check, online_tts.check_key = online_tts.check_key, check_key
            shown, box = [], wx.MessageBox
            wx.MessageBox = lambda msg, *a, **k: shown.append(msg) or wx.NO
            real_modal = dialogs.VoiceServiceDialog.ShowModal
            try:
                win = dialogs.VoiceServiceDialog(audio, cfg, "elevenlabs")
                self.assertEqual(win.GetTitle(), "Configure ElevenLabs")
                fields = [w for w in win.GetChildren() if w.AcceptsFocusFromKeyboard()]
                self.assertIs(fields[0], win.api_key)
                self.assertIsNone(win.region, "the address is for Azure and IBM only")
                self.assertIsInstance(win.api_key.GetPrevSibling(), wx.StaticText, "the field has a name")
                win.EndModal = lambda code: win.SetReturnCode(code)
                win.api_key.SetValue("bad")
                win.on_ok(None)
                self.assertIn("Invalid API key", shown[-1])
                self.assertNotIn("bad", shown[-1])
                self.assertEqual(online_tts.get_key(cfg, "elevenlabs"), "", "a refused key is not saved")
                win.Destroy()

                def modal(win):                     # what a user does: paste the key, Enter
                    win.EndModal = lambda code: win.SetReturnCode(code)
                    win.api_key.SetValue("test-key-1")
                    win.on_ok(None)
                    return win.GetReturnCode()
                dialogs.VoiceServiceDialog.ShowModal = modal
                self.assertTrue(audio._configure())
                self.assertEqual(asked[-1], ("elevenlabs", "test-key-1", "", ""))
                self.assertEqual(audio.synth.GetStringSelection(), "ElevenLabs (online)")
                self.assertIn("Asha (female)", audio.voice.GetStrings())
                self.assertNotIn("test-key-1", (TMP / "gui.json").read_text("utf-8"))
                # OK without a key: asks, and No goes back to the Configure button
                audio.synth.SetSelection(audio._synths.index("azure_tts"))
                audio._fill_voices()
                self.assertFalse(audio._valid(audio._collect()))
                self.assertIn("Microsoft Azure Speech: API key not configured. Configure it now?", shown[-1])
                azure = dialogs.VoiceServiceDialog(audio, cfg, "azure_tts")
                self.assertIsNotNone(azure.region)
                self.assertIsNone(azure.model)
                azure.api_key.SetValue("k")
                self.assertFalse(azure._complete())
                self.assertIn("region of the Azure", shown[-1])
                azure.Destroy()
            finally:
                online_tts.check_key, wx.MessageBox = real_check, box
                dialogs.VoiceServiceDialog.ShowModal = real_modal
            audio.synth.SetSelection(audio._synths.index("elevenlabs"))
            audio._fill_voices()
            sp = audio._speech()
            self.assertEqual(sp["synth"], "elevenlabs")
            self.assertNotIn("test-key-1", json.dumps(sp))
            self.assertEqual(online_tts.unprotect(sp["api_key"]), "test-key-1")
            audio.synth.SetSelection(audio._synths.index("sarvam_tts"))
            audio._fill_voices()
            self.assertIn("Kavya", audio.voice.GetStrings(), "Sarvam AI's voices are known without a key")
            audio.synth.SetSelection(audio._synths.index("gemini_tts"))
            audio._fill_voices()
            self.assertIn("Kore", audio.voice.GetStrings(), "Gemini's voices are known without a key")
            offline = [i for i, k in enumerate(audio._synths) if not online_tts.is_online(k)]
            if offline:
                audio.synth.SetSelection(offline[0])
                audio._fill_voices()
                self.assertFalse(audio.configure.IsEnabled(), "offline voices need no key")
                self.assertIn("free, no API key", audio.synth.GetStringSelection())
            audio.Destroy()
            daisy = dialogs.SpeechFileDialog(frame, cfg, True, pages=book, labels=["1", "2"],
                                             book="Book - DAISY", folder=str(TMP), title="Book", lang="kn")
            o = daisy._collect()
            self.assertEqual((o["title"], o["lang"], o["book_folder"]), ("Book", "kn", "Book - DAISY"))
            daisy.Destroy()
            # File, Convert files and Tools, Transliterate
            from sharadareader import convertdlg
            conv = convertdlg.ConvertDialog(frame, cfg, [str(path)])
            self.assertEqual(conv.paths, [str(path)])
            conv.Destroy()
            tdlg = convertdlg.TransliterateDialog(frame, cfg, {"selection": "ಕನ್ನಡ",
                                                               "document": "ಕನ್ನಡ ನಾಡು"})
            tdlg.target.SetSelection([k for k, _ in tdlg.targets].index("devanagari"))
            tdlg._update()
            self.assertEqual(tdlg.result.GetValue(), "कन्नड")
            self.assertEqual([k for k, _ in tdlg.scopes], ["selection", "document", "typed"])
            tdlg.Destroy()
            self.assertNotEqual(frame.GetMenuBar().FindMenuItem("Tools", "Transliterate..."),
                                wx.NOT_FOUND)
            self.assertNotEqual(frame.GetMenuBar().FindMenuItem("File", "Convert files (pandoc)..."),
                                wx.NOT_FOUND)
            self.assertIn("{query}", dialogs.SEARCH_ENGINES["Google"])
            self.assertIn("q=odu+reader", dialogs.search_url(cfg, "odu reader"))
        finally:
            frame.Destroy()
            for _ in range(5):              # let wx really delete the windows before exit
                wx.Yield()
            app.Destroy()


class PageImageMathTests(unittest.TestCase):
    """The size rules of the page image beside the text (no window needed)."""

    def test_fit_and_zoom(self):
        from sharadareader import pageimage as pi
        self.assertAlmostEqual(pi.fit_scale(1000, 500), 0.5)
        self.assertEqual(pi.fit_scale(0, 500), 1.0)                # no picture
        self.assertEqual(pi.fit_scale(10, 100000), pi.MAX_SCALE)   # never bigger than the limit
        self.assertEqual(pi.fit_scale(100000, 1), pi.MIN_SCALE)
        self.assertAlmostEqual(pi.zoom_step(1.0, True), 1.25)
        self.assertAlmostEqual(pi.zoom_step(1.0, False), 0.8)
        self.assertEqual(pi.zoom_step(pi.MAX_SCALE, True), pi.MAX_SCALE)
        self.assertEqual(pi.zoom_step(pi.MIN_SCALE, False), pi.MIN_SCALE)

    def test_closed_document_makes_no_image(self):
        from sharadareader.document import Document
        calls = []
        doc = Document(path="x.pdf", kind="pdf", title="x", pages=[],
                       image_renderer=lambda i, dpi: calls.append(i) or "image",
                       closer=lambda: calls.append("closed"))
        self.assertEqual(doc.render_image(0, 72), "image")
        doc.close()
        self.assertIsNone(doc.render_image(0, 72))                 # asked for too late
        self.assertEqual(calls, [0, "closed"])


@unittest.skipIf(os.environ.get("SHARADA_SKIP_GUI"), "GUI test disabled")
class PageImagePaneTests(unittest.TestCase):
    """View, Page image beside the text: the page of a PDF next to its text, following the
    page turns, hidden and shown again, remembered."""

    def _pdf(self):
        import pymupdf
        path = TMP / "pane.pdf"
        pdf = pymupdf.open()
        for i in range(3):
            page = pdf.new_page()
            page.insert_text((72, 80), f"Page number {i + 1}", fontsize=20)
        pdf.save(str(path))
        pdf.close()
        return path

    def _wait(self, pane, wx):
        import time
        end = time.monotonic() + 20
        while pane.loading and time.monotonic() < end:
            wx.Yield()
            time.sleep(0.02)
        wx.Yield()

    def test_pane(self):
        import wx
        from sharadareader.app import MainFrame
        app = wx.App(False)
        cfg = Config(TMP / "pane.json")
        cfg["general"]["auto_ocr_empty_pages"] = False
        cfg["speech"]["use_screen_reader"] = False
        frame = MainFrame(cfg)
        try:
            pane = frame.page_image
            self.assertFalse(pane.IsShown())                    # hidden until asked for
            frame.open_path(str(self._pdf()))
            self.assertFalse(pane.IsShown())
            frame.Show()
            frame.show_page_image_pane(True, announce=False)
            self.assertTrue(pane.IsShown())
            self.assertTrue(frame._items["Page image beside the text"].IsChecked())
            self.assertTrue(cfg["view"]["page_image_beside_text"])
            self._wait(pane, wx)
            self.assertEqual(pane.index, 0)
            self.assertIsNotNone(pane.image)
            self.assertIsNotNone(pane.bitmap)
            self.assertGreater(pane.image.width, 500)            # A4 at 150 dpi: about 1240
            # the text keeps its place and stays editable beside the picture
            self.assertIn("Page number 1", frame.view.value())
            self.assertTrue(frame.view.ctrl.IsShown())
            # page turns move the picture with the text
            frame.go_to_page(2, announce=False)
            self._wait(pane, wx)
            self.assertEqual(pane.index, 2)
            self.assertIsNotNone(pane.image)
            first = pane._cache.get(0)
            frame.go_to_page(0, announce=False)               # kept: no waiting
            self.assertFalse(pane.loading)
            self.assertIs(pane.image, first)
            # size: + makes it bigger, 0 fits the width again
            fit = pane.scale()
            pane.set_zoom(2 * fit)
            self.assertAlmostEqual(pane.scale(), 2 * fit)
            pane.set_zoom(0)
            self.assertAlmostEqual(pane.scale(), fit, places=3)
            # hidden and shown again
            frame.show_page_image_pane(False, announce=False)
            self.assertFalse(pane.IsShown())
            self.assertIsNone(pane.image)                      # nothing kept while hidden
            self.assertFalse(cfg["view"]["page_image_beside_text"])
            frame.show_page_image_pane(True, announce=False)
            self._wait(pane, wx)
            self.assertIsNotNone(pane.image)
            # a text file has no page images: the pane says so
            txt = TMP / "pane.txt"
            txt.write_text("Only text here.", "utf-8")
            frame.open_path(str(txt))
            self.assertIsNone(pane.image)
            self.assertIn("no page images", pane.message)
            frame.close_document()
            self.assertIsNone(pane.doc)
        finally:
            frame.Destroy()
            for _ in range(5):
                wx.Yield()
            app.Destroy()


class _FakeSynth:
    """Stands for a SAPI voice: 0.01 s of silence per character, so timings are predictable."""

    def __init__(self, cfg):
        self.name, self.missing, self.spoken = "Test voice", set(), []

    def for_text(self, text):
        pass

    def to_wav(self, text, path):
        import wave
        self.spoken.append(text)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\0\0" * int(22050 * 0.01 * len(text)))


class AudioBookTests(unittest.TestCase):
    """Speech into WAV files and DAISY 2.02 books (a stand-in voice; one real SAPI check)."""

    PAGES = [[Block(HEADING, "Chapter One", 1), Block(PARAGRAPH, "First paragraph."),
              Block(PARAGRAPH, "Second paragraph & more.")],
             [Block(PARAGRAPH, "Still chapter one, page two."), Block(HEADING, "A part", 3),
              Block(TABLE, rows=[["a", "b"], ["c", "d"]])],
             [Block(HEADING, "Chapter Two", 1), Block(PARAGRAPH, "Last words.")]]

    def test_sections(self):
        from sharadareader import audiobook as ab
        secs = ab.sections(self.PAGES)
        self.assertEqual([s.title for s in secs], ["Chapter One", "A part", "Chapter Two"])
        self.assertEqual([s.level for s in secs], [1, 2, 1], "no level is skipped (h1 then h3)")
        plain = ab.sections([[Block(PARAGRAPH, "x")], [Block(PARAGRAPH, "y")]])
        self.assertEqual([s.title for s in plain], ["Page 1", "Page 2"], "no headings: one section per page")

    def test_wav(self):
        import wave
        from sharadareader import audiobook as ab
        out = TMP / "audio" / "book.wav"
        out.parent.mkdir(exist_ok=True)
        files = ab.save_audio(self.PAGES, str(out), {}, synth_factory=_FakeSynth)
        self.assertEqual(files, [out])
        with wave.open(str(out)) as w:
            self.assertGreater(w.getnframes() / w.getframerate(), 1.0)
        pages = ab.save_audio(self.PAGES, str(out), {}, per_page=True, synth_factory=_FakeSynth)
        self.assertEqual([p.name for p in pages], ["book - page 001.wav", "book - page 002.wav",
                                                   "book - page 003.wav"])

    def test_daisy(self):
        import wave
        from xml.etree import ElementTree as ET
        from sharadareader import audiobook as ab
        folder = TMP / "daisy"
        shutil.rmtree(folder, ignore_errors=True)
        ab.export_daisy(self.PAGES, str(folder), "Test & Book", {}, "en", ["i", "ii", "iii"],
                        synth_factory=_FakeSynth)
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual(names, ["content.html", "ncc.html", "s001.smil", "s001.wav", "s002.smil",
                                 "s002.wav", "s003.smil", "s003.wav"])

        def xml(name):                                  # well-formed, DOCTYPE left out
            text = (folder / name).read_text("utf-8")
            return ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", text))

        import re
        ns = "{http://www.w3.org/1999/xhtml}"
        ncc, content = xml("ncc.html"), xml("content.html")
        ids = {e.get("id") for e in content.iter() if e.get("id")}
        heads = [e for e in ncc.iter() if e.tag in (ns + "h1", ns + "h2")]
        self.assertEqual(heads[0].get("class"), "title")
        pages = [e for e in ncc.iter() if e.get("class") == "page-normal"]
        self.assertEqual(["".join(e.itertext()) for e in pages], ["i", "ii", "iii"], "print pages")
        meta = {m.get("name"): m.get("content") for m in ncc.iter(ns + "meta") if m.get("name")}
        self.assertEqual((meta["dc:format"], meta["ncc:multimediaType"], meta["dc:title"]),
                         ("Daisy 2.02", "audioFullText", "Test & Book"))
        for si in (1, 2, 3):
            smil = xml(f"s{si:03d}.smil")
            with wave.open(str(folder / f"s{si:03d}.wav")) as w:
                length = w.getnframes() / w.getframerate()
            last = -1.0
            for a in smil.iter("audio"):
                b = float(a.get("clip-begin")[4:-1])
                e = float(a.get("clip-end")[4:-1])
                self.assertTrue(last <= b < e <= length + 0.001, (si, b, e, length))
                last = e
            for t in smil.iter("text"):
                self.assertIn(t.get("src").split("#")[1], ids, "every SMIL text points into the content")
        for a in ncc.iter(ns + "a"):
            file, frag = a.get("href").split("#")
            self.assertIn(f'id="{frag}"', (folder / file).read_text("utf-8"))
        with self.assertRaises(ab.AudioError):           # never into a folder that has files
            ab.export_daisy(self.PAGES, str(folder), "x", {}, synth_factory=_FakeSynth)
        self.assertTrue((folder / "ncc.html").exists(), "and the book there is left alone")

    def test_split_choices(self):
        from sharadareader import audiobook as ab
        chapters = ab.sections(self.PAGES, "chapters")
        self.assertEqual([s.title for s in chapters], ["Chapter One", "Chapter Two"])
        pages = ab.sections(self.PAGES, "pages", ["i", "ii", "iii"])
        self.assertEqual([s.title for s in pages], ["Chapter One", "Page ii", "A part", "Chapter Two"],
                         "every page starts a section; its headings stay in the navigation")
        self.assertEqual([s.level for s in pages], [1, 2, 2, 1], "a page sits under its chapter")
        self.assertEqual({it[1] for it in pages[1].items}, {1}, "page ii holds only page ii")
        every = ab.sections([[Block(HEADING, "A", 1), Block(HEADING, "B", 5), Block(PARAGRAPH, "x")]],
                            "all_headings")
        self.assertEqual([(s.title, s.level) for s in every], [("A", 1), ("B", 2)])

    def test_daisy_mp3_by_page(self):
        from sharadareader import audiobook as ab
        if not ab.mp3_available():
            self.skipTest("lameenc is not installed")
        folder = TMP / "daisy_mp3"
        shutil.rmtree(folder, ignore_errors=True)
        ab.export_daisy(self.PAGES, str(folder), "Book", {}, "en", None, synth_factory=_FakeSynth,
                        split="pages", audio_format="mp3", bitrate=48)
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual([n for n in names if n.endswith(".mp3")], ["s001.mp3", "s002.mp3", "s003.mp3", "s004.mp3"])
        self.assertFalse([n for n in names if n.endswith(".wav")], "no WAV left in an MP3 book")
        for n in names:
            if n.endswith(".smil"):
                text = (folder / n).read_text("utf-8")
                self.assertIn(n.replace(".smil", ".mp3"), text)
        mp3 = (folder / "s001.mp3").read_bytes()
        self.assertTrue(mp3[:3] == b"ID3" or (mp3[0] == 0xFF and mp3[1] & 0xE0 == 0xE0), "an MP3 frame")

    def test_audio_mp3_by_headings(self):
        from sharadareader import audiobook as ab
        if not ab.mp3_available():
            self.skipTest("lameenc is not installed")
        out = TMP / "audio_mp3" / "book.mp3"
        out.parent.mkdir(exist_ok=True)
        files = ab.save_audio(self.PAGES, str(out), {}, synth_factory=_FakeSynth, split="headings")
        self.assertEqual([f.name for f in files], ["book - 001 Chapter One.mp3", "book - 002 A part.mp3",
                                                   "book - 003 Chapter Two.mp3"])
        self.assertTrue(all(f.stat().st_size > 100 for f in files))

    def test_text_audio_splits(self):
        """Save text to audio: every way of splitting, the names, and what is read."""
        from sharadareader import audiobook as ab
        labels = ["i", "ii", "iii"]

        def titles(**o):
            return [p.title for p in ab.plan_parts(self.PAGES, labels, o, "Book")]

        self.assertEqual(titles(split="whole"), ["Book"])
        self.assertEqual(titles(split="chapters"), ["Chapter One", "Chapter Two"])
        self.assertEqual(titles(split="headings", level=3), ["Chapter One", "A part", "Chapter Two"])
        self.assertEqual(titles(split="headings", level=2), ["Chapter One", "Chapter Two"])
        self.assertEqual(titles(split="pages"), ["Page i", "Page ii", "Page iii"])
        self.assertEqual(titles(split="every_pages", every_pages=2), ["Pages i to ii", "Page iii"])
        self.assertEqual(len(titles(split="paragraphs", every_paragraphs=3)), 3, "8 pieces, 3 a file")
        self.assertEqual(titles(split="marker", marker="still"), ["Chapter One", "Still chapter one, page two."])
        plain = [[Block(PARAGRAPH, "x")], [Block(PARAGRAPH, "y")]]
        self.assertEqual([p.title for p in ab.plan_parts(plain, ["1", "2"], {"split": "chapters"})],
                         ["Page 1", "Page 2"], "no headings: a file per page")
        said = ab.audio_units(self.PAGES, labels, {"say_pages": True})
        self.assertEqual([u.text for u in said if u.say_page], ["Page i.", "Page ii.", "Page iii."])
        pages = ab.plan_parts(self.PAGES, labels, {"split": "pages", "say_pages": True})
        self.assertEqual(pages[1].units[0].text, "Page ii.", "the page is said at the start of its own file")
        # names
        self.assertEqual(ab.file_stems(["A", "B"], "Gita"), ["Gita - 01 - A", "Gita - 02 - B"])
        self.assertEqual(ab.file_stems(["A"], "Gita"), ["Gita"], "one file: the book name")
        self.assertEqual(ab.file_stems(["A", "B"], "G", "{n} of {total} {title} p{page} {x}", 3, 0, ["5", "9"]),
                         ["000 of 2 A p5 {x}", "001 of 2 B p9 {x}"])
        self.assertEqual(ab.file_stems(["A/B?", "A/B?"], "G", "{title}"), ["A_B_", "A_B_ (2)"])
        self.assertEqual(len(ab.file_stems(["t"] * 120, "G")[0].split(" - ")[1]), 3, "001 for 120 files")
        # what is read
        sel, labs = ab.choose_pages(self.PAGES, labels, "selection", 1, selection="one\n\ntwo")
        self.assertEqual(([b.text for b in sel[0]], labs), (["one", "two"], ["ii"]))
        self.assertEqual(ab.choose_pages(self.PAGES, labels, "range", 0, 2, 3)[1], ["ii", "iii"])
        self.assertEqual(ab.choose_pages(self.PAGES, labels, "page", 2)[1], ["iii"])
        names, note = ab.preview_names(self.PAGES, labels, {"split": "chapters", "format": "wav"}, "Book")
        self.assertEqual(names, ["Book - 01 - Chapter One.wav", "Book - 02 - Chapter Two.wav"])
        long = ab._sentences("Word. " * 300)
        self.assertTrue(all(len(t) <= ab.CHUNK for t in long) and "".join(long).count("Word.") == 300)

    def test_text_audio_files(self):
        """Files by minutes and by size, the folder, the playlist, keeping old files, and stopping."""
        import threading
        import wave
        from sharadareader import audiobook as ab
        base = TMP / "text_audio"
        shutil.rmtree(base, ignore_errors=True)
        long = [[Block(HEADING, "Start", 1)] + [Block(PARAGRAPH, f"Sentence number {i}. " * 20)
                                                  for i in range(40)]]
        report: dict = {}
        files = ab.save_text_audio(long, None, str(base), "Long: book", {}, {
            "split": "minutes", "minutes": 1, "format": "wav", "pause": 0.1}, synth_factory=_FakeSynth,
            report=report)
        self.assertEqual(report["folder"], base / "Long_ book", "a folder named after the book")
        self.assertGreater(len(files), 2)
        for f in files:
            with wave.open(str(f)) as w:
                self.assertLessEqual(w.getnframes() / w.getframerate(), 60.5, f.name)
        self.assertEqual(files[0].name, "Long_ book - 01 - Start.wav")
        playlist = report["playlist"].read_text("utf-8").splitlines()
        self.assertEqual(playlist[0], "#EXTM3U")
        self.assertEqual([ln for ln in playlist if ln.endswith(".wav")], [f.name for f in files])
        self.assertFalse([p for p in report["folder"].iterdir() if p.name.startswith(".sharada")],
                         "no work folder is left")
        # by size: 0.98 of a megabyte of 16-bit 22 kHz audio is about 23 seconds
        size = ab.save_text_audio(long, None, str(base / "size"), "B", {}, {
            "split": "size", "size_mb": 1, "format": "wav", "own_folder": False}, synth_factory=_FakeSynth)
        self.assertTrue(all(f.stat().st_size <= ab.MB for f in size), [f.stat().st_size for f in size])
        self.assertGreater(len(size), 4)
        # a file that is there is kept: the new one gets a number
        again = ab.save_text_audio(self.PAGES, None, str(base / "size"), "B", {}, {
            "split": "whole", "format": "wav", "exists": "number"}, synth_factory=_FakeSynth)
        self.assertEqual(again[0].name, "B.wav")
        again = ab.save_text_audio(self.PAGES, None, str(base / "size"), "B", {}, {
            "split": "whole", "format": "wav", "exists": "number"}, synth_factory=_FakeSynth)
        self.assertEqual(again[0].name, "B (2).wav")
        # stopped at the start of the third file: the two finished files are kept
        stop = threading.Event()

        def progress(done, total):
            if done == 6:                                 # the end of page 2
                stop.set()

        with self.assertRaises(ab.Cancelled) as cm:
            ab.save_text_audio(self.PAGES, None, str(base / "stop"), "S", {}, {
                "split": "pages", "format": "wav", "playlist": False}, progress=progress, cancel=stop,
                synth_factory=_FakeSynth)
        self.assertEqual([f.name for f in cm.exception.files], ["S - 01 - Page 1.wav", "S - 02 - Page 2.wav"])
        self.assertEqual(sorted(p.name for p in (base / "stop" / "S").iterdir()),
                         ["S - 01 - Page 1.wav", "S - 02 - Page 2.wav"])

    def test_mp3_tags(self):
        from sharadareader import audiobook as ab
        tag = ab.id3_tag({"TIT2": "ಅಧ್ಯಾಯ 1", "TRCK": "1/3", "TPE1": ""})
        self.assertEqual(tag[:5], b"ID3\x03\x00")
        size = (tag[6] << 21) | (tag[7] << 14) | (tag[8] << 7) | tag[9]
        self.assertEqual(size, len(tag) - 10)
        self.assertIn("ಅಧ್ಯಾಯ 1".encode("utf-16-le"), tag)
        self.assertNotIn(b"TPE1", tag, "empty frames are left out")
        if not ab.mp3_available():
            self.skipTest("lameenc is not installed")
        base = TMP / "mp3_tags"
        shutil.rmtree(base, ignore_errors=True)
        files = ab.save_text_audio(self.PAGES, None, str(base), "Book", {}, {
            "split": "chapters", "format": "mp3", "bitrate": 32, "author": "Me"}, synth_factory=_FakeSynth)
        data = files[1].read_bytes()
        self.assertEqual(data[:3], b"ID3")
        for text in ("Chapter Two", "Book", "Me", "2/2", "Speech"):
            self.assertIn(text.encode("utf-16-le"), data[:400], text)

    def test_daisy_details(self):
        """Author, publisher, ISBN, no page numbers, the heading level and a ZIP file."""
        import zipfile
        from sharadareader import audiobook as ab
        folder = TMP / "daisy_details" / "My book"
        shutil.rmtree(folder.parent, ignore_errors=True)
        report: dict = {}
        ab.export_daisy(self.PAGES, str(folder), "My book", {}, "kn", ["i", "ii", "iii"], synth_factory=_FakeSynth,
                        report=report, split="headings", level=1, author="A. Writer", publisher="Press",
                        identifier="978-81-0000-000-0", page_numbers=False, make_zip=True)
        ncc = (folder / "ncc.html").read_text("utf-8")
        for meta in ('name="dc:creator" content="A. Writer"', 'name="dc:publisher" content="Press"',
                     'name="dc:identifier" content="978-81-0000-000-0"', 'name="dc:language" content="kn"',
                     'name="ncc:pageNormal" content="0"'):
            self.assertIn(meta, ncc)
        self.assertNotIn("page-normal", ncc)
        self.assertEqual(len([p for p in folder.iterdir() if p.suffix == ".smil"]), 2, "level 1: two chapters")
        self.assertEqual(report["zip"], folder.parent / "My book.zip")
        with zipfile.ZipFile(report["zip"]) as z:
            self.assertIn("My book/ncc.html", z.namelist())
            self.assertEqual(len(z.namelist()), len(list(folder.iterdir())))

    def test_espeak_variants(self):
        from sharadareader import audiobook as ab
        listing = ("Pty Language       Age/Gender VoiceName          File                 Other Languages\n"
                   " 5  variant          M  Alex                 !v/Alex\n"
                   " 5  variant          F  Andrea               !v\\Andrea\n"
                   " 5  variant         -/M  max                 !v/max\n")
        self.assertEqual([(v.id, v.name) for v in ab.parse_variants(listing)],
                         [("Alex", "Alex (male)"), ("Andrea", "Andrea (female)"), ("max", "max (male)")])

    def test_join_other_formats(self):
        """Pieces in another format (a voice that speaks at 16 kHz, in stereo, or writes the
        extensible WAV header) are joined into the file's own format."""
        import struct
        import wave
        from sharadareader import audiobook as ab
        work = TMP / "join"
        work.mkdir(exist_ok=True)
        a = work / "a.wav"
        with wave.open(str(a), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
            w.writeframes(b"\1\0" * 22050)
        b = work / "b.wav"                               # 16 kHz stereo, WAVE_FORMAT_EXTENSIBLE
        pcm = b"\2\0\2\0" * 8000
        fmt = struct.pack("<HHIIHHHHIH14s", 0xFFFE, 2, 16000, 64000, 4, 16, 22, 16, 3, 1, b"\0" * 14)
        b.write_bytes(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(pcm)) + b"WAVE" +
                      b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm)
        j = ab.WavJoiner(work / "out.wav", pause=0)
        j.add(a, 0)
        j.add(b, 1)
        out = j.close()
        self.assertAlmostEqual(out.clips[1].end - out.clips[1].begin, 0.5, places=2)
        with wave.open(str(work / "out.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (22050, 1, 2))
            self.assertAlmostEqual(w.getnframes() / 22050, 1.5, places=2)

    def test_espeak_voice(self):
        """A Kannada and an English paragraph with eSpeak NG (skipped when it is not installed)."""
        from sharadareader import audiobook as ab
        if not ab.espeak_exe():
            self.skipTest("eSpeak NG is not installed")
        self.assertIn("espeak", ab.available_synths())
        self.assertTrue(any(v.id == "kn" for v in ab.list_voices("espeak")))
        out = TMP / "espeak" / "book.wav"
        out.parent.mkdir(exist_ok=True)
        report: dict = {}
        files = ab.save_audio([[Block(PARAGRAPH, KANNADA + " " + KANNADA), Block(PARAGRAPH, "Hello.")]],
                              str(out), {"synth": "espeak"}, report=report)
        import wave
        with wave.open(str(files[0])) as w:
            self.assertGreater(w.getnframes() / w.getframerate(), 1.0)
        self.assertFalse(report["missing"], "eSpeak NG has a Kannada voice")

    def test_onecore_voice(self):
        """One short sentence with a Windows OneCore voice (skipped without one)."""
        from sharadareader import audiobook as ab
        if sys.platform != "win32":
            self.skipTest("OneCore voices are on Windows only")
        voices = ab.onecore_voices()
        if not voices:
            self.skipTest("no OneCore voice installed")
        synth = ab.OneCoreSynth({"rate": 2})
        try:
            out = TMP / "onecore.wav"
            synth.for_text("Sharada Reader.")
            synth.to_wav("Sharada Reader.", out)
            (rate, width, channels), frames = ab.read_wav(out)
            self.assertGreater(len(frames) / (width * channels * rate), 0.3, "some speech")
        finally:
            synth.close()

    def test_real_voice(self):
        """One short sentence with a real Windows voice (skipped without SAPI)."""
        import wave
        from sharadareader import audiobook as ab
        try:
            synth = ab.SapiSynth({})
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no SAPI: {exc}")
        out = TMP / "real.wav"
        synth.to_wav("Sharada Reader.", out)
        with wave.open(str(out)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels()), (22050, 1))
            self.assertGreater(w.getnframes(), 22050 // 4, "about a second of speech")


class TextPageBreakTests(unittest.TestCase):
    def test_form_feed_is_a_page_break(self):
        p = TMP / "ff.txt"
        p.write_text("Page one text.\n\fPage two text.\n", "utf-8")
        doc = importers.load_document(str(p), Config(TMP / "ff.json"))
        self.assertEqual([[b.text for b in pg.blocks] for pg in doc.pages],
                         [["Page one text."], ["Page two text."]])
        self.assertFalse(doc.pages[1].cont)

    def test_long_text_parts_continue(self):
        from sharadareader.document import paginate_marked
        blocks = [Block(PARAGRAPH, "x" * 30) for _ in range(5)]
        self.assertEqual([c for _, c in paginate_marked(blocks, 70)], [False, True, True])

    def test_word_section_breaks(self):
        import docx
        from docx.enum.section import WD_SECTION
        d = docx.Document()
        d.add_paragraph("One")
        d.add_section(WD_SECTION.CONTINUOUS)
        d.add_paragraph("Two")
        d.add_section(WD_SECTION.NEW_PAGE)
        d.add_paragraph("Three")
        p = TMP / "sections.docx"
        d.save(str(p))
        doc = importers.load_document(str(p), Config(TMP / "sec.json"))
        pages = [[(b.text, b.section) for b in pg.blocks] for pg in doc.pages]
        self.assertEqual(pages, [[("One", False), ("Two", True)], [("Three", True)]])


class BlankLineTests(unittest.TestCase):
    """Text and RTF files: blank lines are shown as real empty lines (not read as "vertical tab"),
    lines stay lines, and saving the file back keeps them."""

    TXT = "Title line\n\nFirst line one\nline two\n\n\n\nAfter three blank lines\n\nLast\n\nName\tCity\nRavi\tMysuru\n"
    RTF = (r"{\rtf1\ansi{\fonttbl\f0 Arial;}\f0 First\par\par Second after one empty\par\par\par "
           r"Third after two empty\line soft break\par}")

    def _view(self):
        import wx
        from sharadareader.editor import PageView
        self.app = wx.App(False)
        self.frame = wx.Frame(None)
        view = PageView(self.frame, Config(TMP / "blank.json"))
        view.plain_lines = True
        return view

    def tearDown(self):
        import wx
        if getattr(self, "frame", None):
            self.frame.Destroy()
            for _ in range(3):
                wx.Yield()
            self.app.Destroy()

    def test_text_file(self):
        cfg = Config(TMP / "blank.json")
        p = TMP / "blank.txt"
        p.write_text(self.TXT, "utf-8")
        doc = importers.load_document(str(p), cfg)
        blocks = doc.pages[0].blocks
        self.assertEqual([b.gap for b in blocks], [0, 1, 3, 1, 1], "the table keeps its blank line too")
        view = self._view()
        view.render(blocks)
        self.assertEqual(view.value(), self.TXT.rstrip("\n"), "shown exactly as in the file")
        self.assertNotIn("\v", view.value())
        view.ctrl.MarkDirty()
        back, _ = view.to_blocks()
        self.assertEqual([(b.text, b.gap) for b in back], [(b.text, b.gap) for b in blocks])
        out = TMP / "blank_saved.txt"
        exporters.export([back], str(out), "src-txt", "t", cfg, source={"encoding": "utf-8", "newline": "\n"})
        self.assertEqual(out.read_text("utf-8"), self.TXT, "saving keeps the blank lines")

    def test_rtf_file(self):
        cfg = Config(TMP / "blank.json")
        p = TMP / "blank.rtf"
        p.write_text(self.RTF, "ascii")
        doc = importers.load_document(str(p), cfg)
        blocks = doc.pages[0].blocks
        self.assertEqual([(b.text, b.gap) for b in blocks], [("First", 0), ("Second after one empty", 1),
                                                             ("Third after two empty\nsoft break", 2)])
        out = TMP / "blank_saved.rtf"
        exporters.export([blocks], str(out), "src-rtf", "t", cfg)
        again = importers.load_document(str(out), cfg).pages[0].blocks
        self.assertEqual([b.gap for b in again], [0, 1, 2], "saving the RTF keeps its empty lines")

    def _word_file(self):
        import docx
        d = docx.Document()
        d.add_paragraph("First paragraph.")
        d.add_paragraph("")
        d.add_paragraph("")
        p = d.add_paragraph("Line one")
        p.add_run().add_break()                   # Shift+Enter in Word
        p.add_run("line two")
        d.add_paragraph("")
        d.add_paragraph("Last paragraph.")
        path = TMP / "blank.docx"
        d.save(str(path))
        return path

    WORD = [("First paragraph.", 0), ("Line one\nline two", 2), ("Last paragraph.", 1)]

    def test_word_file(self):
        """Empty paragraphs of a Word document are blank lines; saving as Word keeps them."""
        cfg = Config(TMP / "blank.json")
        doc = importers.load_document(str(self._word_file()), cfg)
        blocks = doc.pages[0].blocks
        self.assertEqual([(b.text, b.gap) for b in blocks], self.WORD)
        out = TMP / "blank_saved.docx"
        exporters.export([blocks], str(out), "docx", "t", cfg, source=doc.source)
        again = importers.load_document(str(out), cfg).pages[0].blocks
        self.assertEqual([(b.text, b.gap) for b in again], self.WORD)

    def test_vertical_tab_in_text_file(self):
        cfg = Config(TMP / "blank.json")
        p = TMP / "vt.txt"
        p.write_bytes(b"One\x0btwo\nthree\n\nFour\n")
        blocks = importers.load_document(str(p), cfg).pages[0].blocks
        self.assertEqual([(b.text, b.gap) for b in blocks], [("One\ntwo\nthree", 0), ("Four", 1)])

    def test_document_view_blank_lines(self):
        from sharadareader.docview import blocks_from_json
        from sharadareader.richhtml import blocks_to_html
        blocks = [Block(PARAGRAPH, "a"), Block(PARAGRAPH, "b\vc"), Block(PARAGRAPH, "d")]
        blocks[1].gap, blocks[2].gap = 2, 1
        html = blocks_to_html(blocks, mode="view")
        self.assertEqual(html.count('<p class="blank"><br></p>'), 3)
        self.assertIn("<p>b<br>c</p>", html)
        self.assertNotIn("\v", html)
        self.assertNotIn("blank", blocks_to_html(blocks), "files get no empty paragraphs")
        back = blocks_from_json([{"k": "P", "p": [["a", 0]]}, {"k": "E"}, {"k": "E"},
                                 {"k": "P", "p": [["b\nc", 0]]}, {"k": "E"},
                                 {"k": "P", "p": [["d", 0]]}])
        self.assertEqual([(b.text, b.gap) for b in back], [("a", 0), ("b\nc", 2), ("d", 1)])

    def test_page_view_lines_of_other_documents(self):
        """Word, PDF and other documents in the page view: line breaks are real lines (no
        vertical tab), blank lines are empty lines, and reading the view back keeps every line
        in its own paragraph."""
        cfg = Config(TMP / "blank.json")
        blocks = importers.load_document(str(self._word_file()), cfg).pages[0].blocks
        pdf = [Block(HEADING, "Chapter", 1), Block(PARAGRAPH, "a line of a PDF\nits next line"),
               Block(PARAGRAPH, "Another paragraph"), Block(LIST_ITEM, "item\nsecond line")]
        view = self._view()
        view.plain_lines = False
        for want in (blocks, pdf):
            view.render(want)
            self.assertNotIn("\v", view.value())
            view.ctrl.MarkDirty()
            back, _ = view.to_blocks()
            self.assertEqual([(b.kind, b.text, b.gap) for b in back],
                             [(b.kind, b.text, b.gap) for b in want])
        view.render(blocks)
        self.assertEqual(view.value(), "First paragraph.\n\n\nLine one\nline two\n\nLast paragraph.")

    def test_last_line_keeps_what_it_is(self):
        """The last list item of a page stayed no list item, and a centred last line not centred,
        when the page was changed; two tables one below the other became one."""
        view = self._view()
        view.plain_lines = False
        table = [["a", "b"], ["1", "2"]]
        for want in ([Block(PARAGRAPH, "text"), Block(LIST_ITEM, "one", flags=8), Block(LIST_ITEM, "two", flags=8)],
                     [Block(PARAGRAPH, "text"), Block(PARAGRAPH, "in the middle", align="c")],
                     [Block(TABLE, rows=table), Block(TABLE, rows=table), Block(PARAGRAPH, "end")]):
            for look in (None, "dark", "system"):
                if look is None:
                    view.render(want)
                else:
                    view.config["view"]["theme"] = look
                    view.apply_theme()
                view.ctrl.MarkDirty()
                back, _ = view.to_blocks()
                self.assertEqual([(b.kind, b.text, b.rows, b.align, b.flags) for b in back],
                                 [(b.kind, b.text, b.rows, b.align, b.flags) for b in want])

    def test_enter_in_a_list(self):
        view = self._view()
        view.plain_lines = False
        view.render([Block(LIST_ITEM, "one", flags=8), Block(PARAGRAPH, "last", align="c")])
        view.set_caret(len("1. one"))
        self.assertEqual(view.handle_enter(), "bullet")
        view.ctrl.WriteText("two")
        self.assertEqual(view.handle_enter(), "bullet")
        self.assertEqual(view.handle_enter(), "List ended")
        back, _ = view.to_blocks()
        self.assertEqual([(b.kind, b.text, b.align) for b in back],
                         [(LIST_ITEM, "one", "l"), (LIST_ITEM, "two", "l"), (PARAGRAPH, "last", "c")])


class MarkdownAndListTests(unittest.TestCase):
    """What is in a Markdown, RTF or Word file is not changed by opening and saving it."""

    MD = ("---\ntitle: A book\n---\n\nIntroduction\n\nA long paragraph follows the short line, which is "
          "no heading of this file.\n\nCHAPTER\n\n- a\n    - b\n        - c\n- d\n\ntext\n\n1. one\n2. two\n"
          "    - deep\n3. three\n\ntext **bold\nover lines** end\n\n---\n\nIn\n1986. A great year\n")

    def setUp(self):
        self.cfg = Config(TMP / "lists.json")
        self.cfg["export"]["include_page_breaks"] = False

    def test_markdown_stays_as_it_was(self):
        path = TMP / "same.md"
        path.write_text(self.MD, "utf-8")
        doc = importers.load_document(str(path), self.cfg)
        blocks = doc.pages[0].blocks
        self.assertFalse([b.text for b in blocks if b.kind == HEADING], "nothing is guessed")
        self.assertEqual([(b.text, b.level) for b in blocks if b.kind == LIST_ITEM],
                         [("a", 0), ("b", 1), ("c", 2), ("d", 0), ("one", 0), ("two", 0), ("deep", 1), ("three", 0)])
        out = TMP / "same-saved.md"
        exporters.export([blocks], str(out), "src-md", "t", self.cfg, source={"newline": "\n"})
        self.assertEqual(out.read_text("utf-8"), self.MD)

    def test_underlined_headings(self):
        got = importers.markdown_to_blocks("Title\n=====\n\nPart\n---\n\ntwo\nlines\n---\n")
        self.assertEqual([(b.kind, b.text, b.level) for b in got], [
            (HEADING, "Title", 1), (HEADING, "Part", 2), (PARAGRAPH, "two\nlines", 0), (PARAGRAPH, "---", 0)])

    def test_rtf_keeps_numbered_lists(self):
        blocks = [Block(HEADING, "Head", 1), Block(PARAGRAPH, "short bold", flags=BOLD),
                  Block(LIST_ITEM, "one", flags=8), Block(LIST_ITEM, "two", flags=8), Block(LIST_ITEM, "dot"),
                  Block(PARAGRAPH, "End of the text.")]
        out = TMP / "numbers.rtf"
        for fmt in ("rtf", "src-rtf"):
            exporters.export([blocks], str(out), fmt, "t", self.cfg)
            again = importers.load_document(str(out), self.cfg).pages[0].blocks
            self.assertEqual([(b.kind, b.text, b.flags) for b in again], [(b.kind, b.text, b.flags) for b in blocks])
        word = (r"{\rtf1\ansi{\listtext\pard\plain 2.\tab}\pard\plain \ls1\ilvl0 second\par"
                r"{\listtext\pard\plain\f2 o\tab}\pard\plain \ls2\ilvl1 round\par"
                r"{\listtext\pard\plain b)\tab}\pard\plain \ls3 letter\par}")
        out.write_text(word, "ascii")
        again = importers.load_document(str(out), self.cfg).pages[0].blocks
        self.assertEqual([(b.kind, b.text, b.flags) for b in again],
                         [(LIST_ITEM, "second", 8), (LIST_ITEM, "round", 0), (LIST_ITEM, "letter", 8)])

    def _numbers(self, doc):
        from sharadareader.document import list_numbers
        blocks = [b for p in doc.pages for b in p.blocks]
        return [(b.text, b.level, n if b.flags & 8 else 0) for b, n in zip(blocks, list_numbers(blocks))
                if b.kind == LIST_ITEM]

    def test_lists_go_on_after_a_paragraph(self):
        """A question paper: "1. 2. (text) 3." is not "1. 2. (text) 1." in any format."""
        text = "1. one\n2. two\n\nChoose one:\n\n3. three\n    - deep\n4. four\n\nText\n\n1. again\n"
        want = [("one", 0, 1), ("two", 0, 2), ("three", 0, 3), ("deep", 1, 0), ("four", 0, 4), ("again", 0, 1)]
        first = TMP / "paper.md"
        first.write_text(text, "utf-8")
        doc = importers.load_document(str(first), self.cfg)
        self.assertEqual(self._numbers(doc), want)
        pages = [p.blocks for p in doc.pages]
        for fmt, name in (("src-md", "p.md"), ("docx", "p.docx"), ("html", "p.html"), ("rtf", "p.rtf")):
            out = TMP / name
            exporters.export(pages, str(out), fmt, "t", self.cfg, source={"newline": "\n"})
            got = self._numbers(importers.load_document(str(out), self.cfg))
            if fmt == "rtf":                                        # RTF is read without inner lists
                got = [(t, 1 if t == "deep" else lv, n) for t, lv, n in got]
            self.assertEqual(got, want, fmt)
            if fmt == "src-md":
                self.assertEqual(out.read_text("utf-8"), text)

    def test_numbers_are_in_text_braille_and_speech(self):
        from sharadareader import audiobook, braille
        item = lambda t, n=0: Block(LIST_ITEM, t, flags=8, number=n)
        blocks = [item("one"), item("two"), Block(PARAGRAPH, "text"), item("three", 3), Block(LIST_ITEM, "dot")]
        out = TMP / "numbers.txt"
        exporters.export([blocks], str(out), "txt", "t", self.cfg)
        self.assertEqual([l for l in out.read_text("utf-8-sig").splitlines() if l],
                         ["  1. one", "  2. two", "text", "  3. three", "  - dot"])
        self.assertEqual([b.text for b in braille.braille_blocks([blocks], None, {})],
                         ["1. one", "2. two", "text", "3. three", "dot"])
        said = [u.text for u in audiobook.audio_units([blocks], ["1"], {}) if hasattr(u, "text")]
        if said:
            self.assertEqual(said, ["1. one", "2. two", "text", "3. three", "dot"])
        self.assertEqual(blocks[0].text, "one", "the document itself is not changed")

    def test_changed_lists_are_counted_again(self):
        from copy import deepcopy
        from sharadareader.document import list_numbers, renumber
        item = lambda t, n=0, lv=0: Block(LIST_ITEM, t, lv, flags=8, number=n)
        old = [item("one"), item("two"), Block(PARAGRAPH, "text"), item("three", 3), item("four"), item("five")]

        def after(change):
            new = deepcopy(old)
            for b, n in zip(new, list_numbers(new)):
                b.number = n if b.kind == LIST_ITEM else 0
            change(new)
            return [n for b, n in zip(new, list_numbers(renumber(old, new))) if b.kind == LIST_ITEM]

        self.assertEqual(after(lambda b: None), [1, 2, 3, 4, 5])
        self.assertEqual(after(lambda b: b.pop(0)), [1, 3, 4, 5])
        self.assertEqual(after(lambda b: b.pop(3)), [1, 2, 3, 4])
        self.assertEqual(after(lambda b: b.pop(4)), [1, 2, 3, 4])
        self.assertEqual(after(lambda b: b.insert(4, item("new", 4))), [1, 2, 3, 4, 5, 6])
        self.assertEqual(after(lambda b: b.insert(5, Block(PARAGRAPH, "x"))), [1, 2, 3, 4, 5])
        self.assertEqual(after(lambda b: b.insert(0, item("new", 1))), [1, 2, 3, 3, 4, 5])
        self.assertEqual(after(lambda b: b.pop(2)), [1, 2, 3, 4, 5])

    def test_word_counts_as_word_does(self):
        import docx
        d = docx.Document()
        para = lambda t, s=None: d.add_paragraph(t, style=s)
        para("a", "List Number")
        para("", "List Number")
        para("words")
        para("b", "List Number")
        para("in b", "List Number 2")
        para("c", "List Number")
        path = TMP / "word-numbers.docx"
        d.save(str(path))
        got = [n for _t, _l, n in self._numbers(importers.load_document(str(path), self.cfg))]
        self.assertEqual(got, [1, 3, 1, 4], "an empty item has a number too")

    def test_web_lists(self):
        blocks, _ = importers.html_to_blocks(
            "<ol start=5><li><p>five</p><ul><li>dot</li></ul></li><li value=9>nine<p>more</p></li>"
            "<li>ten</li></ol><p>x</p><ol><li>one</li></ol>")
        self.assertEqual([(b.kind, b.text, b.level, b.number) for b in blocks],
                         [(LIST_ITEM, "five", 0, 5), (LIST_ITEM, "dot", 1, 0), (LIST_ITEM, "nine", 0, 9),
                          (PARAGRAPH, "more", 0, 0), (LIST_ITEM, "ten", 0, 10), (PARAGRAPH, "x", 0, 0),
                          (LIST_ITEM, "one", 0, 0)])
        from sharadareader.richhtml import blocks_to_html
        self.assertEqual(blocks_to_html(blocks[:3]),
                         '<ol start="5"><li>five<ul><li>dot</li></ul></li><li value="9">nine</li></ol>')

    def test_word_lists_start_at_one(self):
        import docx
        from docx.oxml.ns import qn
        item = lambda t, lv=0: Block(LIST_ITEM, t, lv, flags=8)
        blocks = [item("a"), item("b"), item("b1", 1), item("c"), Block(PARAGRAPH, "between"), item("d"), item("e")]
        out = TMP / "numbers.docx"
        exporters.export([blocks], str(out), "docx", "t", self.cfg)
        ids = [p._p.pPr.numPr.numId.val for p in docx.Document(str(out)).paragraphs if p._p.pPr is not None
               and p._p.pPr.numPr is not None]
        self.assertEqual(len(ids), 6)
        self.assertEqual((ids[0], ids[4]), (ids[3], ids[5]))
        self.assertNotEqual(ids[0], ids[4], "the second list starts at 1 again")
        numbering = docx.Document(str(out)).part.numbering_part.element
        starts = numbering.findall(".//" + qn("w:startOverride"))
        self.assertEqual({s.get(qn("w:val")) for s in starts}, {"1"})
        again = importers.load_document(str(out), self.cfg).pages[0].blocks
        self.assertEqual([(b.kind, b.text, b.level, b.flags) for b in again],
                         [(b.kind, b.text, b.level, b.flags) for b in blocks])


class LongTextTests(unittest.TestCase):
    """Texts with very long paragraphs open quickly: they are shown in pages of the usual size,
    and saving puts everything back as it was."""

    def setUp(self):
        self.cfg = Config(TMP / "long.json")

    def _round_trip(self, name, data, fmt):
        path = TMP / name
        path.write_bytes(data.encode("utf-8"))
        doc = importers.load_document(str(path), self.cfg)
        out = TMP / ("saved-" + name)
        exporters.export([p.blocks for p in doc.pages], str(out), fmt, "t", self.cfg, source=doc.source)
        return doc, out.read_bytes().decode("utf-8")

    def test_no_blank_lines(self):
        text = "\n".join(f"Line {i} of a log, {KANNADA} ends here" for i in range(3000)) + "\n"
        doc, saved = self._round_trip("log.txt", text, "src-txt")
        self.assertGreater(doc.page_count, 20)
        self.assertLess(max(len(p.text()) for p in doc.pages), 6100)
        self.assertTrue(all(p.cont for p in doc.pages[1:]), "no page breaks of the document")
        self.assertEqual(saved, text)

    def test_one_line(self):
        text = " ".join(f"Sentence {i} is here." for i in range(4000)) + "\n"
        doc, saved = self._round_trip("line.txt", text, "src-txt")
        self.assertGreater(doc.page_count, 10)
        self.assertEqual(saved, text)
        self.assertTrue(all(p.text().endswith(".") for p in doc.pages), "cut after a sentence")
        joined = "\u0c95\u0ccd\u0cb7\u0cbf" * 9000                     # no space at all
        doc, saved = self._round_trip("letters.txt", joined + "\n", "src-txt")
        self.assertEqual(saved.strip(), joined)
        self.assertTrue(all(p.text().startswith("\u0c95") for p in doc.pages), "never inside a letter")

    def test_long_markdown_list_and_numbers(self):
        text = "\n".join(f"{i}. item number {i} with some more words in it" for i in range(1, 900)) + "\n"
        doc, saved = self._round_trip("numbers.md", text, "src-md")
        self.assertGreater(doc.page_count, 2)
        self.assertEqual(saved, text)
        for p in doc.pages[1:]:
            want = int(p.blocks[0].text.split()[2])
            self.assertEqual(p.blocks[0].number, -want, "the list goes on with its number")

    def test_web_page_with_only_line_breaks(self):
        import time
        text = "<html><body>" + "<br>".join(f"line {i} <b>bold</b> {KANNADA}" for i in range(12000)) + "</body></html>"
        path = TMP / "breaks.html"
        path.write_text(text, "utf-8")
        t = time.perf_counter()
        doc = importers.load_document(str(path), self.cfg)
        self.assertLess(time.perf_counter() - t, 5, "it took minutes")
        self.assertGreater(doc.page_count, 40)
        self.assertEqual(sum(p.text().count("bold") for p in doc.pages), 12000)
        self.assertTrue(all(b.valid_runs() for p in doc.pages for b in p.blocks), "bold words stay bold")
        self.cfg["export"]["include_page_breaks"] = False
        out = TMP / "breaks-saved.html"
        exporters.export([p.blocks for p in doc.pages], str(out), "html", "t", self.cfg)
        again = importers.load_document(str(out), self.cfg)
        self.assertEqual(sum(1 for p in again.pages for b in p.blocks if b.join is None), 1,
                         "saved as the one paragraph it was")

    def test_split_and_rejoin(self):
        import random
        from sharadareader.document import rejoin, split_block
        rnd = random.Random(1)
        for _ in range(300):
            runs = [["".join(rnd.choice("ab \n.\u0964\u0ccd") for _ in range(rnd.randint(1, 30))),
                     rnd.randint(0, 3)] for _ in range(12)]
            text = "".join(t for t, _ in runs)
            b = Block(PARAGRAPH, text, runs=runs, gap=2)
            parts = split_block(b, 10)
            self.assertTrue(all(p.valid_runs() or not p.text for p in parts))
            whole, = rejoin(parts)
            self.assertEqual((whole.text, whole.gap), (text, 2))

    def test_places_in_the_shown_text(self):
        """A match, heading or footnote is looked for in page_display_text: its places must be
        those of the text control, blank lines and list numbers included."""
        from sharadareader.editor import display_offsets, page_display_text
        blocks = [Block(PARAGRAPH, "one"), Block(PARAGRAPH, "two", gap=3), Block(HEADING, "three", 1, gap=1)]
        blocks += [Block(LIST_ITEM, f"n{i}", flags=8) for i in range(1, 12)] + [Block(PARAGRAPH, "last")]
        text = page_display_text(blocks)
        self.assertTrue(text.startswith("one\n\n\n\ntwo\n\nthree\n1. n1\n"), text)
        for b, at in zip(blocks, display_offsets(blocks)):
            want = b.text if b.kind != LIST_ITEM else f"{b.text[1:]}. {b.text}"
            self.assertTrue(text.startswith(want, at), (b, at))


class OpenInWindowTests(unittest.TestCase):
    """Opening, finding and changing a document in the real window."""

    def setUp(self):
        import wx
        from sharadareader import app as appmod
        self.wx, self.appmod = wx, appmod
        self.app = wx.App(False)
        self.cfg = Config(TMP / "openwin.json")
        self.cfg["speech"]["use_screen_reader"] = False
        self.cfg["general"]["auto_ocr_empty_pages"] = False
        self.cfg["general"]["page_chars"] = 200
        self.frame = appmod.MainFrame(self.cfg)
        self.said = []
        self.frame.speaker.announce = lambda msg, interrupt=True: self.said.append(msg)
        self.box, wx.MessageBox = wx.MessageBox, lambda msg, *a, **k: self.said.append(msg) or wx.NO

    def tearDown(self):
        wx = self.wx
        if self.frame.doc:
            self.frame.view.mark_clean()
            self.frame.doc.modified = False
        self.frame.close_document()
        wx.MessageBox = self.box
        self.frame.Destroy()
        for _ in range(5):
            wx.Yield()
        self.app.Destroy()

    def _pump(self, done, seconds=20):
        import time
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            self.wx.Yield()
            time.sleep(0.01)
        return done()

    def _text(self):
        path = TMP / "places.txt"
        body = "\n\n\n".join(f"Paragraph {i} is here,\nwith a second line of words." for i in range(1, 41))
        path.write_text(body + "\n", "utf-8")
        return path

    def test_find_lands_on_the_word(self):
        f = self.frame
        f.open_path(str(self._text()))
        self.assertGreater(f.doc.page_count, 5)
        for n in (12, 30, 3):
            f.find_state.text, f.find_state.all_pages = f"Paragraph {n} ", True
            f.find_next(False)
            a, b = f.view.selection()
            self.assertEqual(f.view.value()[a:b], f"Paragraph {n} ")

    def test_changing_a_page_keeps_the_blank_lines_before_it(self):
        path = self._text()
        before = path.read_text("utf-8")
        f = self.frame
        f.open_path(str(path))
        f.go_to_page(2, announce=False)
        f.view.set_caret(0)
        f.view.ctrl.WriteText("X")
        self.assertTrue(f.save())
        now = path.read_text("utf-8")
        self.assertEqual(now.replace("X", "", 1), before)

    def test_text_size_keeps_bold_text_and_headings(self):
        import docx
        d = docx.Document()
        d.add_heading("A heading", 6)
        d.add_paragraph().add_run("All bold").bold = True
        path = TMP / "bold.docx"
        d.save(str(path))
        f = self.frame
        f.open_path(str(path))
        kinds = [(b.kind, b.text, b.flags & BOLD) for b in f.doc.pages[0].blocks]
        for delta in (-4, 4, 4):
            f.view.ctrl.MarkDirty()
            f.zoom(delta)
            self.assertEqual([(b.kind, b.text, b.flags & BOLD) for b in f.doc.pages[0].blocks], kinds)

    def test_numbers_of_a_list_while_editing(self):
        text = "1. one\n2. two\n\nChoose one:\n\n3. three\n4. four\n5. five\n"
        path = TMP / "paper-edit.md"
        path.write_text(text, "utf-8")
        f = self.frame
        lines = lambda: [l for l in f.view.value().split("\n") if l]

        def remove(line):
            at = f.view.value().index(line)
            f.view.select(at, at + len(line) + 1)
            f.view.ctrl.WriteText("")
            f.sync_page()
            f.render_current(0)

        f.open_path(str(path))
        self.assertEqual(lines(), ["1. one", "2. two", "Choose one:", "3. three", "4. four", "5. five"])
        remove("3. three")
        self.assertEqual(lines()[3:], ["3. four", "4. five"], "counted again")
        remove("1. one")
        self.assertEqual(lines(), ["1. two", "Choose one:", "3. four", "4. five"])
        remove("Choose one:")
        self.assertEqual(lines(), ["1. two", "3. four", "4. five"], "a number that was given stays")
        f.save()
        self.assertEqual(path.read_text("utf-8"), "1. two\n3. four\n4. five\n")

    def test_theme_is_not_a_change(self):
        f = self.frame
        f.open_path(str(self._text()))
        f.set_theme("dark")
        f.set_theme("system")
        self.assertFalse(f.view.is_modified() or f.doc.modified)

    def test_protected_pdf(self):
        import pymupdf
        path = TMP / "locked.pdf"
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), "Secret text of the page")
        pdf.save(str(path), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="right", owner_pw="own")
        pdf.close()
        f, asked = self.frame, []
        answers = ["wrong", "right"]
        f._password = lambda wrong=False: asked.append(wrong) or answers.pop(0)
        f.open_path(str(path))
        self.assertEqual(asked, [False, True])
        self.assertIn("Secret text", f.view.value())
        f._password = lambda wrong=False: None
        f.open_path(str(path))
        self.assertIsNone(f.doc)
        self.assertIn("Opening cancelled", self.said[-1:] + [f.GetStatusBar().GetStatusText(0)])

    def test_closing_does_not_wait_for_ocr(self):
        import threading
        import time
        from PIL import Image
        img = TMP / "slow.png"
        Image.new("RGB", (300, 200), "white").save(img)
        release, mod = threading.Event(), self.appmod
        old = mod.create_engine, mod.recognize_page
        mod.create_engine = lambda cfg, key=None: type("E", (), {
            "key": "fake", "check": lambda s: (True, ""), "cancel": None})()
        mod.recognize_page = lambda doc, i, cfg, eng: release.wait(30) and [Block(PARAGRAPH, "late")]
        try:
            f = self.frame
            f.open_path(str(img))
            f.ocr_pages([0], auto=True)
            time.sleep(0.2)
            t = time.monotonic()
            self.wx.MessageBox = lambda *a, **k: self.wx.YES        # stop OCR and close
            f.open_path(str(self._text()))
            self.assertLess(time.monotonic() - t, 5, "the window waited for the page being recognised")
            self.assertIn("Paragraph 1", f.view.value())
            self.assertFalse(f.ocr_thread)
            release.set()
            self._pump(lambda: False, 0.5)
            self.assertNotIn("late", f.view.value())
            self.assertFalse(f.doc.modified)
        finally:
            release.set()
            mod.create_engine, mod.recognize_page = old

    def test_next_page_of_a_pdf_is_read_in_advance(self):
        import pymupdf
        path = TMP / "ahead.pdf"
        pdf = pymupdf.open()
        for i in range(4):
            pdf.new_page().insert_text((72, 72), f"Text of page number {i + 1} is long enough to be read")
        pdf.save(str(path))
        pdf.close()
        f = self.frame
        f.open_path(str(path))
        self.assertIsNotNone(f.doc.pages[0].blocks)
        self.assertTrue(self._pump(lambda: f.doc.pages[1].blocks is not None))
        self.assertIsNone(f.doc.pages[2].blocks)


class PdfSpeedTests(unittest.TestCase):
    def test_page_labels(self):
        rules = [{"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                 {"startpage": 4, "prefix": "", "style": "D", "firstpagenum": 1},
                 {"startpage": 7, "prefix": "A-", "style": "D", "firstpagenum": 5},
                 {"startpage": 9, "prefix": "", "style": "A", "firstpagenum": 26},
                 {"startpage": 11, "prefix": "Cover", "style": "", "firstpagenum": 1}]
        self.assertEqual(importers._page_labels(rules, 12), [
            "i", "ii", "iii", "iv", "1", "2", "3", "A-5", "A-6", "Z", "AA", "Cover"])
        self.assertEqual(importers._page_labels([], 2), ["", ""])

    def test_labels_are_those_of_the_pages(self):
        import pymupdf
        path = TMP / "labels.pdf"
        pdf = pymupdf.open()
        for _ in range(40):
            pdf.new_page()
        pdf.set_page_labels([{"startpage": 0, "prefix": "", "style": "R", "firstpagenum": 2},
                             {"startpage": 6, "prefix": "B", "style": "D", "firstpagenum": 1},
                             {"startpage": 19, "prefix": "", "style": "a", "firstpagenum": 3}])
        pdf.save(str(path))
        want = [p.get_label() for p in pdf]
        pdf.close()
        doc = importers.load_document(str(path), Config(TMP / "labels.json"))
        self.assertEqual([p.label for p in doc.pages], want)
        doc.close()

    def test_table_among_thousands_of_drawings(self):
        """Letters drawn as outlines and maps made a page take many seconds; a table on such a
        page is still found."""
        import random
        import time
        import pymupdf
        rnd = random.Random(2)
        pdf = pymupdf.open()
        page = pdf.new_page()
        shape = page.new_shape()
        for k in range(3000):                    # small letters
            x, y = 40 + k % 60 * 9, 40 + k // 60 * 7
            shape.draw_curve((x, y), (x + 1, y - 3), (x + 3, y))
            shape.draw_line((x + 3, y), (x + 3, y + 2))
            shape.finish(fill=(0, 0, 0), width=0.1)
        for r in range(4):                       # a table below them
            for c in range(3):
                rect = pymupdf.Rect(60 + c * 100, 500 + r * 30, 160 + c * 100, 530 + r * 30)
                shape.draw_rect(rect)
                shape.finish(width=0.5)
        shape.commit()
        for r in range(4):
            for c in range(3):
                page.insert_text((70 + c * 100, 520 + r * 30), f"r{r}c{c}")
        plan = pdf.new_page()
        shape = plan.new_shape()
        for _ in range(3000):
            x, y = rnd.uniform(40, 500), rnd.uniform(60, 780)
            shape.draw_line((x, y), (x + 10, y) if rnd.random() < .5 else (x, y + 10))
            shape.finish(width=0.3)
        shape.commit()
        plan.insert_text((72, 40), "The map of the town")
        path = TMP / "drawings.pdf"
        pdf.save(str(path))
        pdf.close()
        doc = importers.load_document(str(path), Config(TMP / "drawings.json"))
        t = time.perf_counter()
        tables = [b for b in doc.ensure_page(0).blocks if b.kind == TABLE]
        self.assertEqual([b.rows for b in tables], [[[f"r{r}c{c}" for c in range(3)] for r in range(4)]])
        self.assertEqual([b.text for b in doc.ensure_page(1).blocks], ["The map of the town"])
        self.assertLess(time.perf_counter() - t, 6)
        doc.close()


class OcrPauseTests(unittest.TestCase):
    """OCR of a scanned PDF can be stopped and continued later, also after the book is closed:
    every recognised page is kept on disk with the pages still to read."""

    def _scan(self, name: str, pages: int = 4) -> Path:
        import io as _io
        import pymupdf
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (300, 400), "white").save(buf, "PNG")
        path = TMP / name
        pdf = pymupdf.open()
        for _ in range(pages):
            pg = pdf.new_page()
            pg.insert_image(pg.rect, stream=buf.getvalue())
        pdf.save(str(path))
        pdf.close()
        return path

    def test_book_store(self):
        from sharadareader import ocrstore
        path = self._scan("store.pdf")
        root = TMP / "store-root"
        store = ocrstore.BookStore(str(path), 4, root)
        para = Block(PARAGRAPH, "ಒಂದು ಸಾಲು\nಇನ್ನೊಂದು")
        para.gap = 2
        store.pause([1, 2, 3])
        store.save_page(1, [Block(HEADING, "Title", 1), para])
        self.assertEqual(store.paused(), [2, 3], "a page read is no longer waiting")
        moved = TMP / "renamed copy.pdf"
        shutil.copyfile(path, moved)                  # found again under another name
        again = ocrstore.BookStore(str(moved), 4, root)
        got = again.pages()
        self.assertEqual(list(got), [1])
        self.assertEqual([(b.kind, b.text, b.level, b.gap) for b in got[1]],
                         [(HEADING, "Title", 1, 0), (PARAGRAPH, "ಒಂದು ಸಾಲು\nಇನ್ನೊಂದು", 0, 2)])
        self.assertEqual(again.paused(), [2, 3])
        again.clear_pause()
        self.assertEqual(again.paused(), [])
        other = ocrstore.BookStore(str(self._scan("other.pdf", 3)), 3, root)
        self.assertEqual(other.pages(), {}, "another book has nothing saved")
        again.forget()
        self.assertEqual(ocrstore.BookStore(str(path), 4, root).pages(), {})

    def test_correcting_kept(self):
        """Correcting beside the page can stop and go on later: the corrected text, the pages
        marked as corrected and the page reached are kept with the recognised pages."""
        from sharadareader import ocrstore
        path = self._scan("correct.pdf")
        root = TMP / "correct-root"
        store = ocrstore.BookStore(str(path), 4, root)
        store.pause([2, 3])
        store.save_page(0, [Block(PARAGRAPH, "ತಪ್ಪು")])
        store.save_page(0, [Block(PARAGRAPH, "ಸರಿ")])      # the correction replaces the OCR text
        store.set_checked(0)
        store.set_correcting_at(1)
        again = ocrstore.BookStore(str(path), 4, root)
        self.assertEqual(again.pages()[0][0].text, "ಸರಿ")
        self.assertEqual(again.checked(), {0})
        self.assertEqual(again.correcting_at(), 1)
        self.assertEqual(again.paused(), [2, 3], "a stopped recognition is kept too")
        again.touch()
        again.clear_pause()
        self.assertEqual((again.checked(), again.correcting_at()), ({0}, 1))
        again.set_checked(0, False)
        again.set_correcting_at(None)
        self.assertEqual((again.checked(), again.correcting_at()), (set(), None))

    @unittest.skipIf(os.environ.get("SHARADA_SKIP_GUI"), "GUI test disabled")
    def test_stop_and_continue_after_reopening(self):
        import time as _t
        import wx
        from sharadareader import app as appmod
        from sharadareader.ocr import OcrCancelled
        path = self._scan("pause.pdf")
        cfg = Config(TMP / "pause.json")
        cfg["general"]["auto_ocr_empty_pages"] = False
        cfg["ocr"]["ocr_next_page"] = False
        cfg["ocr"]["background"] = True
        cfg["speech"]["use_screen_reader"] = False
        state = {"stop_at": 2}

        class FakeEngine:
            cancel = None

            def check(self):
                return True, ""

        def fake_recognize(doc, i, config, engine):
            if i == state["stop_at"]:
                engine.cancel.set()                   # the user stops in the middle of page 3
                raise OcrCancelled()
            return [Block(PARAGRAPH, f"Text of page {i + 1}")]

        old = appmod.create_engine, appmod.recognize_page, wx.MessageBox
        appmod.create_engine = lambda config: FakeEngine()
        appmod.recognize_page = fake_recognize
        boxes = []
        # a message box would wait for a person: record it and answer No instead
        wx.MessageBox = lambda msg, *a, **k: boxes.append(msg) or wx.NO
        app = wx.App(False)
        frame = appmod.MainFrame(cfg)

        def wait():
            end = _t.time() + 60
            while frame.ocr_thread is not None and _t.time() < end:
                wx.Yield()
                _t.sleep(0.02)
            for _ in range(10):
                wx.Yield()

        try:
            frame.open_path(str(path))
            frame.ocr_pages([0, 1, 2, 3], background=True)
            wait()
            texts = [p.text() for p in frame.doc.pages]
            self.assertEqual(texts[:2], ["Text of page 1", "Text of page 2"])
            self.assertNotEqual(frame.doc.pages[2].source, "ocr")
            self.assertEqual(frame._ocr_store.paused(), [2, 3])
            frame.doc.modified = False
            self.assertTrue(frame.close_document())
            frame.open_path(str(path))                # opened again: pages 1-2 are there
            self.assertEqual(frame.doc.pages[1].source, "ocr")
            self.assertEqual(frame.doc.pages[1].text(), "Text of page 2")
            state["stop_at"] = -1
            frame.continue_ocr()
            wait()
            self.assertEqual([p.text() for p in frame.doc.pages],
                             [f"Text of page {i}" for i in range(1, 5)])
            self.assertEqual(frame._ocr_store.paused(), [])
            self.assertEqual(boxes, [])
        finally:
            if frame.ocr_cancel:
                frame.ocr_cancel.set()
            wait()
            if frame.doc:
                frame.view.mark_clean()
                frame.doc.modified = False
            frame.close_document()
            appmod.create_engine, appmod.recognize_page, wx.MessageBox = old
            frame.Destroy()
            for _ in range(3):
                wx.Yield()
            app.Destroy()


class PreprocessTests(unittest.TestCase):
    """Image preparation: uneven light is evened out, small text is enlarged, a clean page is left
    as it is (measured with Tesseract: a shaded photo with small text went from 0 to 41 of 42 words)."""

    @staticmethod
    def _page(size, shade):
        from PIL import Image, ImageChops, ImageDraw, ImageFont
        img = Image.new("L", (1300, 420), 250)
        d = ImageDraw.Draw(img)
        font = ImageFont.truetype("arial.ttf", size)
        for i in range(4):
            d.text((40, 60 + i * 80), "Sharada Reader reads printed pages aloud.", fill=30, font=font)
        if shade:
            grad = Image.linear_gradient("L").rotate(90).resize(img.size).point(lambda v: 90 + v * 165 // 255)
            img = ImageChops.multiply(img, grad)
        return img

    def test_light_and_size(self):
        from sharadareader.ocr import preprocess as pp
        shaded, clean = self._page(13, True), self._page(40, False)
        self.assertGreaterEqual(pp.light_spread(shaded), pp.UNEVEN)
        self.assertLess(pp.light_spread(clean), pp.UNEVEN)
        flat = pp.flatten_light(shaded)
        self.assertLess(pp.light_spread(flat), pp.UNEVEN, "the light is even afterwards")
        self.assertGreater(pp.enlarge_factor(pp.text_line_height(flat), flat.size), 1.5, "small text is enlarged")
        self.assertEqual(pp.enlarge_factor(pp.text_line_height(clean), clean.size), 1.0)
        self.assertEqual(pp.enlarge_factor(5, (20000, 20000)), 1.0, "never beyond the pixel limit")
        out = pp.prepare(clean.convert("RGB"), {"deskew": False})
        self.assertEqual(out.size, (clean.width + 2 * pp.MARGIN, clean.height + 2 * pp.MARGIN))


class OnlineProviderTests(unittest.TestCase):
    """Claude and Azure OCR: the request they make and how the answer is read (no network: the
    HTTP call is replaced by a stand-in)."""

    def _cfg(self):
        cfg = Config(TMP / "providers.json")
        cfg["ocr"]["languages"] = ["kan"]
        return cfg

    def _claude(self, answer):
        """Recognise a blank page with Claude; answer is the JSON reply, or an HTTP status code.
        Returns (text or exception, the request that was sent)."""
        import io
        import urllib.error
        from unittest import mock
        from PIL import Image
        from sharadareader.ocr import ENGINES
        sent = []

        class Reply(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=None):
            sent.append(req)
            if isinstance(answer, int):
                body = io.BytesIO(json.dumps({"type": "error", "error": {
                    "type": "authentication_error", "message": "invalid x-api-key"}}).encode())
                raise urllib.error.HTTPError(req.full_url, answer, "error", {}, body)
            return Reply(json.dumps(answer).encode("utf-8"))

        eng = ENGINES["claude"](self._cfg())
        with mock.patch("urllib.request.urlopen", urlopen):
            try:
                result = eng.recognize(Image.new("RGB", (40, 20), "white"), api_key="k")
            except Exception as exc:
                result = exc
        return result, sent

    def test_claude(self):
        from sharadareader.ocr import ENGINES, OcrError, cloud
        self.assertFalse(ENGINES["claude"](self._cfg()).check()[0], "without a key the engine says so")
        text, sent = self._claude({"stop_reason": "end_turn", "content": [
            {"type": "thinking", "thinking": "", "signature": "x"},
            {"type": "text", "text": "```\nಕನ್ನಡ ಪಠ್ಯ\n```"}]})
        self.assertEqual(text, "ಕನ್ನಡ ಪಠ್ಯ", "only the text, without code fences or thinking")
        req = sent[0]
        self.assertEqual(req.full_url, cloud.CLAUDE_URL)
        self.assertEqual(req.get_header("X-api-key"), "k")
        self.assertEqual(req.get_header("Anthropic-version"), cloud.CLAUDE_API_VERSION)
        self.assertEqual(req.get_header("Anthropic-beta"), cloud.CLAUDE_FALLBACK_BETA)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], cloud.CLAUDE_DEFAULT_MODEL)
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("Kannada", body["system"])
        self.assertEqual(body["messages"][0]["content"][0]["type"], "image")
        self.assertNotIn("temperature", body)

        refused, _ = self._claude({"stop_reason": "refusal", "content": []})
        self.assertIsInstance(refused, OcrError)
        self.assertIn("declined", str(refused))
        bad_key, sent = self._claude(401)
        self.assertIsInstance(bad_key, OcrError)
        self.assertEqual(str(bad_key), cloud.CLAUDE_ERRORS[401])
        self.assertEqual(len(sent), 1, "a wrong key is not asked again")

    def test_azure(self):
        from sharadareader.ocr import ENGINES, cloud
        answer = {"readResult": {"blocks": [{"lines": [{"text": "first"}, {"text": "second"}]},
                                            {"lines": [{"text": "next block"}]}]}}
        self.assertEqual(cloud.azure_read_text(answer), "first\nsecond\n\nnext block")
        self.assertEqual(cloud.azure_read_text({}), "")
        cfg = self._cfg()
        cfg["ocr"]["azure_endpoint"] = "http://not-secure.example"
        from PIL import Image
        with self.assertRaises(Exception):          # only an https endpoint is used
            ENGINES["azure"](cfg).recognize(Image.new("RGB", (10, 10)), api_key="k")


class ChromeOcrDownloadTests(unittest.TestCase):
    """Getting Chrome's OCR library straight from Google's update server: reading the answer,
    unpacking the CRX3 package, checking its SHA-256. Uses a small stand-in package, never the network."""

    ANSWER = (")]}'\n" + '{"response":{"app":[{"appid":"x","status":"ok","updatecheck":{"status":"ok",'
              '"urls":{"url":[{"codebase":"http://dl.example/a/"},{"codebase":"https://dl.example/a/"}]},'
              '"manifest":{"version":"153.8","packages":{"package":[{"name":"lib_153.crx3",'
              '"hash_sha256":"ABCD","size":1234}]}}}}]}}')

    def setUp(self):
        self.old = os.environ.get("SHARADA_LOCAL_DATA")
        os.environ["SHARADA_LOCAL_DATA"] = str(TMP / "screenai-local")
        shutil.rmtree(TMP / "screenai-local", ignore_errors=True)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("SHARADA_LOCAL_DATA", None)
        else:
            os.environ["SHARADA_LOCAL_DATA"] = self.old

    @staticmethod
    def _crx(path: Path, files: dict) -> Path:
        import io
        import struct
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        header = b"\x0a\x04test"                     # stands for the signed CRX3 header
        path.write_bytes(b"Cr24" + struct.pack("<II", 3, len(header)) + header + buf.getvalue())
        return path

    def test_answer(self):
        from sharadareader.ocr import screenai_download as sd
        comp = sd.parse_answer(self.ANSWER)
        self.assertEqual((comp.version, comp.size, comp.sha256), ("153.8", 1234, "abcd"))
        self.assertEqual(comp.url, "https://dl.example/a/lib_153.crx3", "only an https address is used")
        with self.assertRaises(Exception):
            sd.parse_answer('{"response":{"app":[{"updatecheck":{"status":"noupdate"}}]}}')
        body = sd.request_body()["request"]
        self.assertEqual(body["app"][0]["appid"], sd.APP_ID)
        self.assertEqual(body["acceptformat"], "crx3")

    def test_unpack_and_found(self):
        from sharadareader.ocr import screenai_download as sd
        from sharadareader.ocr.screenai import find_library
        crx = self._crx(TMP / "good.crx3", {"chrome_screen_ai.dll": b"MZ", "files_list_ocr.txt": "a\n",
                                            "models/m.bin": b"1"})
        target = sd.library_root() / "153.8"
        sd.unpack(crx, target)
        self.assertTrue((target / "models" / "m.bin").is_file())
        old = os.environ.pop("SHARADA_SCREENAI", None), os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(TMP / "no-chrome")     # Chrome's own copy must not count here
        try:
            self.assertEqual(find_library(), target, "the downloaded copy is found like Chrome's own")
        finally:
            if old[0] is not None:
                os.environ["SHARADA_SCREENAI"] = old[0]
            if old[1] is not None:
                os.environ["LOCALAPPDATA"] = old[1]
        bad = self._crx(TMP / "bad.crx3", {"../evil.txt": "x", "chrome_screen_ai.dll": b"MZ"})
        with self.assertRaises(Exception):
            sd.unpack(bad, sd.library_root() / "9.9")
        self.assertFalse((sd.library_root() / "evil.txt").exists())
        (TMP / "notcrx.bin").write_bytes(b"PK\x03\x04")
        with self.assertRaises(Exception):
            sd.unpack(TMP / "notcrx.bin", sd.library_root() / "9.8")

    def test_install_checks_sha256(self):
        import hashlib
        from sharadareader.ocr import screenai_download as sd
        src = self._crx(TMP / "src.crx3", {"chrome_screen_ai.dll": b"MZ", "files_list_ocr.txt": "a\n"})
        good = sd.Component("160.1", "https://x/lib.crx3", hashlib.sha256(src.read_bytes()).hexdigest(),
                            src.stat().st_size, "lib.crx3")
        saved = sd.download
        steps = []
        sd.download = lambda url, dest, progress=None, cancel=None, timeout=60: shutil.copyfile(src, dest)
        try:
            with self.assertRaises(Exception):          # a wrong checksum is refused, nothing is kept
                sd.install(component=sd.Component("160.0", good.url, "00" * 32, good.size, "lib.crx3"))
            self.assertFalse((sd.library_root() / "160.0").exists())
            self.assertFalse((sd.library_root() / "lib.crx3").exists(), "the download is removed")
            folder = sd.install(lambda d, t, m=None: steps.append(m), component=good)
            self.assertTrue((folder / "chrome_screen_ai.dll").is_file())
            self.assertIn("Unpacking Chrome OCR...", steps)
        finally:
            sd.download = saved


class BumpVersionTests(unittest.TestCase):
    """tools/bump_version.py, used by bump_version.cmd, on a copy of the three files."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import bump_version
        self.bv = bump_version
        self.root = TMP / "bump"
        shutil.rmtree(self.root, ignore_errors=True)
        for f in bump_version.FILES:
            dest = self.root / f.relative_to(bump_version.ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)

    def read(self, f):
        with open(self.root / f.relative_to(self.bv.ROOT), encoding="utf-8", newline="") as h:
            return h.read()

    def test_bump(self):
        old = self.bv.current_version(self.root)
        major, minor, _ = self.bv.parse(old)
        new = f"{major}.{minor + 1}.0"
        self.assertEqual(self.bv.bump(new, self.root, today="2030-01-02"), old)
        self.assertEqual(self.bv.current_version(self.root), new)
        self.assertIn(f'#define SHARADA_VERSION "{new}"', self.read(self.bv.NATIVE))
        log = self.read(self.bv.CHANGELOG)
        self.assertIn(f"## {new} - 2030-01-02", log)
        self.assertLess(log.index(f"## {new} -"), log.index(f"## {old} -"))

    def test_refused(self):
        old = self.bv.current_version(self.root)
        before = [self.read(f) for f in self.bv.FILES]
        for bad in ("4.6", "abc", "4.6.0.1", old, "0.0.1"):
            with self.assertRaises(self.bv.BumpError, msg=bad):
                self.bv.bump(bad, self.root)
        self.assertEqual([self.read(f) for f in self.bv.FILES], before)

    def test_changelog(self):
        text = "# Changelog\r\n\r\nIntro.\r\n\r\n## 4.6.0 - unreleased\r\n\r\n- New.\r\n"
        self.assertEqual(self.bv.changelog(text, "4.6.0", "2030-01-02"),
                         "# Changelog\r\n\r\nIntro.\r\n\r\n## 4.6.0 - 2030-01-02\r\n\r\n- New.\r\n")
        text = "# Changelog\n\n## 4.5.0 - 2026-12-11\n\n- Old.\n"
        self.assertEqual(self.bv.changelog(text, "4.6.0", "2030-01-02"),
                         "# Changelog\n\n## 4.6.0 - 2030-01-02\n\n## 4.5.0 - 2026-12-11\n\n- Old.\n")


class FreezeTests(unittest.TestCase):
    """The window must never stay locked: a waiting dialog is found, and a stuck window is
    written to the log with where it was stuck."""

    def test_blocking_dialog_is_found(self):
        from sharadareader.winfocus import pick_blocking_window
        owners = {11: 1, 12: 11, 13: 0, 14: 1}         # 12 belongs to a dialog of the window
        get_owner = owners.get
        wins = [(13, True, True), (12, True, True), (11, True, False), (1, True, False)]
        self.assertEqual(pick_blocking_window(wins, 1, get_owner), 12)
        # hidden or disabled windows, and windows of other owners, are not it
        self.assertIsNone(pick_blocking_window([(13, True, True), (14, False, True), (11, True, False)],
                                               1, get_owner))
        self.assertIsNone(pick_blocking_window([], 1, get_owner))

    def test_freeze_watch_logs_once_and_when_back(self):
        from sharadareader.watchdog import FreezeWatch
        now = [100.0]
        w = FreezeWatch(limit=10, clock=lambda: now[0])
        w.beat()
        now[0] = 105
        self.assertIsNone(w.check())
        now[0] = 112
        with self.assertLogs("sharadareader.watchdog", "WARNING") as logs:
            self.assertEqual(w.check(), "stuck")
        self.assertIn("has not answered for 12 seconds", logs.output[0])
        self.assertIn("test_freeze_watch_logs_once_and_when_back", logs.output[0])   # where
        now[0] = 130
        self.assertIsNone(w.check())                     # said once, not every check
        w.beat()
        with self.assertLogs("sharadareader.watchdog", "WARNING") as logs:
            self.assertEqual(w.check(), "back")
        self.assertIn("answers again after 30 seconds", logs.output[0])
        self.assertIsNone(w.check())


if __name__ == "__main__":
    unittest.main()
