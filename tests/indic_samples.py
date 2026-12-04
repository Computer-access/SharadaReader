"""Ground-truth Indian language texts and helpers to render / score OCR.

Used by tests/test_python.py and tools/indic_ocr_benchmark.py.
Text is rendered with wxPython so complex-script shaping (conjuncts, matras)
is done by Windows exactly like a printed page.
"""
from __future__ import annotations

import io
import random
import unicodedata

SAMPLES = {
    "san": ("Sanskrit",
            "धर्मक्षेत्रे कुरुक्षेत्रे समवेता युयुत्सवः। मामकाः पाण्डवाश्चैव किमकुर्वत सञ्जय॥ "
            "सत्यमेव जयते नानृतं सत्येन पन्था विततो देवयानः। विद्या ददाति विनयं विनयाद्याति पात्रताम्॥"),
    "hin": ("Hindi",
            "भारत एक विशाल देश है। यहाँ अनेक भाषाएँ बोली जाती हैं और लोग मिलजुलकर रहते हैं। "
            "शिक्षा हर बच्चे का अधिकार है। पुस्तकें पढ़ने से ज्ञान बढ़ता है और सोचने की शक्ति विकसित होती है।"),
    "kan": ("Kannada",
            "ಕರ್ನಾಟಕವು ಭಾರತದ ದಕ್ಷಿಣ ಭಾಗದಲ್ಲಿರುವ ಒಂದು ರಾಜ್ಯ. ಕನ್ನಡ ಇಲ್ಲಿನ ಅಧಿಕೃತ ಭಾಷೆ. "
            "ಪುಸ್ತಕಗಳನ್ನು ಓದುವುದರಿಂದ ಜ್ಞಾನ ಹೆಚ್ಚುತ್ತದೆ. ಶಿಕ್ಷಣವು ಪ್ರತಿಯೊಬ್ಬರ ಹಕ್ಕು ಮತ್ತು ಕರ್ತವ್ಯವಾಗಿದೆ."),
    "tel": ("Telugu",
            "తెలుగు భారతదేశంలో ఎక్కువ మంది మాట్లాడే భాషలలో ఒకటి. పుస్తకాలు చదవడం వల్ల జ్ఞానం పెరుగుతుంది. "
            "విద్య ప్రతి ఒక్కరి హక్కు. మన సంస్కృతిని కాపాడుకోవడం మన బాధ్యత."),
    "mal": ("Malayalam",
            "കേരളം ഇന്ത്യയുടെ തെക്കുപടിഞ്ഞാറൻ ഭാഗത്തുള്ള ഒരു സംസ്ഥാനമാണ്. പുസ്തകങ്ങൾ വായിക്കുന്നത് "
            "അറിവ് വർദ്ധിപ്പിക്കും. വിദ്യാഭ്യാസം എല്ലാവരുടെയും അവകാശമാണ്."),
    "tam": ("Tamil",
            "தமிழ் உலகின் மிகப் பழமையான மொழிகளில் ஒன்றாகும். புத்தகங்களைப் படிப்பதால் அறிவு வளரும். "
            "கல்வி ஒவ்வொருவரின் உரிமை. நம் பண்பாட்டைப் பாதுகாப்பது நம் கடமை."),
}


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def cer(truth: str, got: str) -> float:
    """Character error rate (Levenshtein distance / length) on normalised text."""
    a, b = norm(truth), norm(got)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


def render(text: str, font_px: int = 50, width: int = 2100, face: str = "Nirmala UI"):
    """Render text as a 300-dpi-like page image (PIL RGB). Needs a wx.App."""
    import wx
    from PIL import Image
    font = wx.Font(wx.FontInfo(1).FaceName(face))
    font.SetPixelSize(wx.Size(0, font_px))
    probe = wx.MemoryDC(wx.Bitmap(10, 10))
    probe.SetFont(font)
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if probe.GetTextExtent(trial)[0] > width - 200 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    lines.append(cur)
    line_h = int(font_px * 1.9)
    h = 150 + line_h * len(lines) + 100
    bmp = wx.Bitmap(width, h, 24)
    dc = wx.MemoryDC(bmp)
    dc.SetBackground(wx.WHITE_BRUSH)
    dc.Clear()
    dc.SetFont(font)
    dc.SetTextForeground(wx.BLACK)
    for i, line in enumerate(lines):
        dc.DrawText(line, 100, 120 + i * line_h)
    dc.SelectObject(wx.NullBitmap)
    img = bmp.ConvertToImage()
    return Image.frombytes("RGB", (img.GetWidth(), img.GetHeight()), bytes(img.GetData()))


# Kannada typed in the old Nudi font, as it comes out of such a PDF's text layer
NUDI_GARBAGE = ("PÀ£ÁðlPÀªÀÅ ¨sÁgÀvÀzÀ zÀQët ¨sÁUÀzÀ°ègÀĪÀ MAzÀÄ gÁdå. PÀ£ÀßqÀ E°è£À "
                "C¢üPÀÈvÀ ¨sÁµÉ. ¥ÀĸÀÛPÀUÀ¼À£ÀÄß NzÀĪÀÅzÀjAzÀ eÁÕ£À ºÉZÀÄÑvÀÛzÉ.")


def old_font_pdf(path, code: str = "kan"):
    """PDF page = scanned image + an invisible garbled (old-font) text layer."""
    import pymupdf
    img = degrade(render(SAMPLES[code][1]))
    buf = io.BytesIO()
    img.convert("L").save(buf, "JPEG", quality=85)
    pdf = pymupdf.open()
    page = pdf.new_page(width=img.width * 72 / 300, height=img.height * 72 / 300)
    page.insert_image(page.rect, stream=buf.getvalue())
    page.insert_textbox(page.rect + (20, 20, -20, -20), NUDI_GARBAGE, fontsize=11,
                        render_mode=3)                     # invisible, like OCR'd PDFs
    pdf.set_metadata({"title": "Microsoft Word - old font sample.doc"})
    pdf.save(str(path), garbage=4, deflate=True)
    pdf.close()


def degrade(img, seed: int = 7):
    """Make a clean render look like a mediocre scan."""
    from PIL import Image, ImageFilter
    rnd = random.Random(seed)
    img = img.rotate(1.2, resample=Image.BICUBIC, expand=True, fillcolor=(245, 242, 232))
    img = img.filter(ImageFilter.GaussianBlur(1.1))
    px = img.load()
    w, h = img.size
    for _ in range(w * h // 60):
        x, y = rnd.randrange(w), rnd.randrange(h)
        v = rnd.randrange(90, 200)
        px[x, y] = (v, v, v)
    img = img.point(lambda v: int(v * 0.85 + 20))          # low contrast, grey paper
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=55)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
