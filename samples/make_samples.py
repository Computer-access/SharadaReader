"""Create sample documents for trying Sharada Reader: python samples/make_samples.py"""
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent


def font(size):
    for name in ("arial.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def scanned_page() -> bytes:
    img = Image.new("RGB", (1700, 2200), (250, 248, 240))
    d = ImageDraw.Draw(img)
    d.text((150, 150), "SCANNED CHAPTER", fill="black", font=font(64))
    lines = ["This page is an image, like a scanned book page.",
             "Sharada Reader recognises it with OCR so that a",
             "screen reader can read it aloud.",
             "",
             "Press Ctrl+Shift+O to recognise this page."]
    for i, line in enumerate(lines):
        d.text((150, 330 + i * 70), line, fill=(20, 20, 20), font=font(44))
    img = img.rotate(1.5, expand=False, fillcolor=(250, 248, 240))   # slightly tilted
    import io
    buf = io.BytesIO()
    img.convert("L").save(buf, "PNG", optimize=True)        # grey like a scan, much smaller
    return buf.getvalue()


def main():
    pdf = pymupdf.open()
    p = pdf.new_page()
    p.insert_text((180, 90), "Sharada Reader Sample", fontsize=28, fontname="hebo")
    y = 140
    p.insert_text((72, y), "Introduction", fontsize=18, fontname="hebo")
    y += 28
    for line in ["This sample shows how Sharada Reader turns a PDF page into structured,",
                 "accessible text. Headings are detected from font sizes, so you can",
                 "jump between them with Ctrl+Alt+H or list them with F7."]:
        p.insert_text((72, y), line, fontsize=11)
        y += 15
    y += 20
    p.insert_text((72, y), "Fruit prices", fontsize=18, fontname="hebo")
    y += 20
    rows = [("Fruit", "Price", "Stock"), ("Mango", "60", "120"), ("Banana", "40", "300"),
            ("Jackfruit", "90", "15")]
    x0, w, h = 72, 140, 22
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            rect = pymupdf.Rect(x0 + c * w, y + r * h, x0 + (c + 1) * w, y + (r + 1) * h)
            p.draw_rect(rect, color=(0, 0, 0), width=0.8)
            p.insert_text((rect.x0 + 6, rect.y1 - 6), cell, fontsize=11,
                          fontname="hebo" if r == 0 else "helv")
    y += len(rows) * h + 30
    p.insert_text((72, y), "Things to try", fontsize=18, fontname="hebo")
    y += 22
    for item in ["Next page: Ctrl+Page Down", "Find: Ctrl+F", "Save as Word: Ctrl+Shift+S",
                 "Read aloud: F5"]:
        p.insert_text((90, y), "• " + item, fontsize=11)
        y += 15
    p2 = pdf.new_page()
    p2.insert_image(p2.rect, stream=scanned_page())
    out = HERE / "sample.pdf"
    pdf.save(str(out), garbage=4, deflate=True)
    print("written", out)

    (HERE / "sample.txt").write_text(
        "GETTING STARTED\n\nSharada Reader opens text files too. Wrapped lines like these are\n"
        "joined back into one paragraph so that a screen reader reads them\nsmoothly.\n\n"
        "1.1 Lists\n- first item\n- second item\n\nName\tCity\nRavi\tMysuru\nAsha\tHubballi\n",
        "utf-8")
    print("written", HERE / "sample.txt")
    make_indic_pdf()


def make_indic_pdf():
    """sample_indic.pdf: one scanned-looking page per Indian language (for OCR)."""
    import io
    import sys
    import wx
    sys.path.insert(0, str(HERE.parent / "tests"))
    from indic_samples import SAMPLES, degrade, render
    app = wx.App(False)
    pdf = pymupdf.open()
    for code, (name, text) in SAMPLES.items():
        img = degrade(render(text))
        buf = io.BytesIO()
        img.convert("L").save(buf, "JPEG", quality=85)       # like a real scan
        page = pdf.new_page(width=img.width * 72 / 300, height=img.height * 72 / 300)
        page.insert_image(page.rect, stream=buf.getvalue())
    out = HERE / "sample_indic.pdf"
    pdf.save(str(out), garbage=4, deflate=True)
    print("written", out)
    from indic_samples import old_font_pdf
    old_font_pdf(HERE / "sample_oldfont.pdf")     # Kannada scan + garbled Nudi text layer
    print("written", HERE / "sample_oldfont.pdf")
    app.Destroy()


if __name__ == "__main__":
    main()
