"""Tests for Convert file with Pandoc and Transliterate (no window needed)."""
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from sharadareader import convert, translit

FAKE_PANDOC = textwrap.dedent('''
    import sys
    args = sys.argv[1:]
    if args == ["--version"]:
        print("pandoc 3.1.11")
        sys.exit(0)
    if "fail" in args[0]:
        sys.stderr.write("bad input")
        sys.exit(64)
    out = args[args.index("-o") + 1]
    reader = args[args.index("-f") + 1]
    writer = args[args.index("-t") + 1]
    with open(args[0], encoding="utf-8") as f:
        text = f.read()
    with open(out, "w", encoding="utf-8") as f:
        f.write(reader + ">" + writer + "\\n" + " ".join(args[1:]) + "\\n" + text)
''')


def make_fake_pandoc(folder: Path) -> Path:
    script = folder / "fake_pandoc.py"
    script.write_text(FAKE_PANDOC, encoding="utf-8")
    if sys.platform == "win32":
        exe = folder / "pandoc.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / "pandoc"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sharada_convert_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_targets_and_names(self):
        self.assertNotIn("docx", convert.targets_for("a.DOCX"))
        self.assertIn("txt", convert.targets_for("a.docx"))
        self.assertNotIn("tex", convert.targets_for("paper.tex"))
        self.assertEqual(convert.targets_for("x.org")[0], "txt")
        self.assertTrue(convert.can_read("a.Rtf"))
        self.assertFalse(convert.can_read("a.pdf"))
        self.assertEqual(set(convert.TARGET_ORDER), set(convert.WRITERS))

    def test_output_path_never_overwrites(self):
        src = self.dir / "notes.txt"
        src.write_text("x", encoding="utf-8")
        self.assertEqual(convert.output_path(src, "docx"), self.dir / "notes.docx")
        (self.dir / "notes.docx").write_text("old", encoding="utf-8")
        self.assertEqual(convert.output_path(src, "docx"), self.dir / "notes (2).docx")
        # converting to the file's own format never gives the file itself
        self.assertEqual(convert.output_path(src, "txt"), self.dir / "notes (2).txt")

    def test_text_to_html(self):
        page = convert.text_to_html("one <b>\nline two\n\n\nಕನ್ನಡ\r\n", "T&C")
        self.assertIn("<p>one &lt;b&gt;<br/>\nline two</p>", page)
        self.assertIn("<p>ಕನ್ನಡ</p>", page)
        self.assertIn("<title>T&amp;C</title>", page)
        self.assertEqual(page.count("<p>"), 2)

    def test_read_text_file_encodings(self):
        p = self.dir / "u16.txt"
        p.write_bytes("ಕನ್ನಡ".encode("utf-16"))
        self.assertEqual(convert.read_text_file(p), "ಕನ್ನಡ")
        p.write_bytes("caf\xe9".encode("cp1252"))
        self.assertEqual(convert.read_text_file(p), "caf\xe9")

    def test_command(self):
        pandoc, src, out = Path("pandoc"), self.dir / "a.docx", self.dir / "a.md"
        cmd = convert.command(pandoc, src, "docx", "md", out)
        self.assertEqual(cmd[:8], ["pandoc", str(src), "-f", "docx", "-t", "markdown", "-o", str(out)])
        self.assertIn("--extract-media", cmd)
        cmd = convert.command(pandoc, src, "docx", "txt", self.dir / "a.txt")
        self.assertIn("--wrap=none", cmd)
        self.assertNotIn("--extract-media", cmd)
        cmd = convert.command(pandoc, self.dir / "a.tex", "latex", "rtf", self.dir / "a.rtf")
        self.assertIn("-s", cmd)

    def test_convert_with_a_stand_in_pandoc(self):
        pandoc = make_fake_pandoc(self.dir)
        self.assertEqual(convert.pandoc_version(pandoc), (3, 1, 11))
        self.assertEqual(convert.find_pandoc(str(pandoc)), pandoc)
        src = self.dir / "story.txt"
        src.write_text("first\n\nಎರಡನೆಯ", encoding="utf-8")
        out = convert.convert(src, "docx", pandoc=pandoc)
        self.assertEqual(out, self.dir / "story.docx")
        made = out.read_text(encoding="utf-8")
        self.assertTrue(made.startswith("html>docx\n"))         # text goes in as HTML paragraphs
        self.assertIn("<p>ಎರಡನೆಯ</p>", made)
        self.assertIn("--resource-path " + str(self.dir), made)
        self.assertEqual(list(self.dir.glob("sharada-convert-*")), [])
        tex = self.dir / "paper.tex"
        tex.write_text("\\section{A}", encoding="utf-8")
        out = convert.convert(tex, "rtf", pandoc=pandoc)
        self.assertTrue(out.read_text(encoding="utf-8").startswith("latex>rtf\n"))
        bad = self.dir / "fail.md"
        bad.write_text("x", encoding="utf-8")
        with self.assertRaises(convert.ConvertError) as cm:
            convert.convert(bad, "docx", pandoc=pandoc)
        self.assertIn("bad input", str(cm.exception))
        self.assertFalse((self.dir / "fail.docx").exists())
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.dir / "missing.docx", "txt", pandoc=pandoc)
        with self.assertRaises(convert.ConvertError):
            convert.convert(src, "pdf", pandoc=pandoc)

    @unittest.skipUnless(convert.find_pandoc(), "Pandoc is not installed")
    def test_real_pandoc_round_trip(self):
        src = self.dir / "real.txt"
        src.write_text("Hello ಕನ್ನಡ\n\nSecond paragraph", encoding="utf-8")
        docx = convert.convert(src, "docx")
        self.assertTrue(docx.read_bytes().startswith(b"PK"))
        back = convert.convert(docx, "txt")
        text = back.read_text(encoding="utf-8")
        self.assertIn("Hello ಕನ್ನಡ", text)
        self.assertIn("Second paragraph", text)
        rtf = convert.convert(docx, "rtf")
        rtf_text = rtf.read_text(encoding="utf-8", errors="replace")
        self.assertTrue(rtf_text.startswith("{\\rtf"))
        self.assertIn("Nirmala UI", rtf_text)                  # a font for the Kannada text


class TransliterateTests(unittest.TestCase):
    def t(self, text, source, target, **kw):
        return translit.transliterate(text, source, target, **kw)

    def test_between_indian_scripts(self):
        self.assertEqual(self.t("ಕನ್ನಡ", "kannada", "devanagari"), "कन्नड")
        self.assertEqual(self.t("नमस्ते", "devanagari", "kannada"), "ನಮಸ್ತೇ")
        self.assertEqual(self.t("ਪੰਜਾਬੀ ਸ਼ੇਰ ਪੱਕਾ", "gurmukhi", "devanagari"), "पंजाबी शेर पक्का")
        self.assertEqual(self.t("മലയാളം അവൻ", "malayalam", "kannada"), "ಮಲಯಾಳಂ ಅವನ್")

    def test_roman(self):
        self.assertEqual(self.t("ಕನ್ನಡ", "kannada", "iast"), "kannaḍa")
        self.assertEqual(self.t("saṃskṛtam", "iast", "kannada"), "ಸಂಸ್ಕೃತಮ್")
        self.assertEqual(self.t("ಕಇ", "kannada", "iso"), "ka:i")
        self.assertEqual(self.t("ka:i", "iso", "kannada"), "ಕಇ")
        self.assertEqual(self.t("saMskRtam", "hk", "devanagari"), "संस्कृतम्")

    def test_auto_digits_and_other_text(self):
        self.assertEqual(translit.detect_script("Hello ನಮಸ್ಕಾರ"), "kannada")
        self.assertEqual(self.t("ಪುಟ ೧೨, page 3", translit.AUTO, "devanagari"), "पुट १२, page 3")
        self.assertEqual(self.t("ಪುಟ ೧೨", "kannada", "devanagari", western_digits=True), "पुट 12")

    def test_round_trips(self):
        words = ["ಕರ್ನಾಟಕ", "ವಿದ್ಯಾರ್ಥಿ", "ಶ್ರೀ", "ಕ್ಷೇತ್ರ", "ಜ್ಞಾನ", "ಗೌರವ", "ಪ್ರಪಂಚ"]
        for word in words:
            for scheme in ("iso", "iast", "hk", "itrans"):
                roman = self.t(word, "kannada", scheme)
                self.assertEqual(self.t(roman, scheme, "kannada"), word, (word, scheme, roman))
            for script in ("devanagari", "telugu", "malayalam"):
                other = self.t(word, "kannada", script)
                self.assertEqual(self.t(other, script, "kannada"), word, (word, script))

    def test_choices_have_names(self):
        keys = [k for k, _ in translit.choices()]
        self.assertIn("kannada", keys)
        self.assertIn("itrans", keys)
        self.assertEqual(translit.source_choices()[0][0], translit.AUTO)


if __name__ == "__main__":
    unittest.main()
