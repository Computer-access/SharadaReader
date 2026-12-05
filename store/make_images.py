"""Makes the Microsoft Store images of this app into store/images:
box art 1:1 (2160 x 2160, required), poster art 2:3 (1440 x 2160, recommended).

    .venv\\Scripts\\python store\\make_images.py

Text is drawn by Windows (wxPython), so Kannada and Devanagari letters join correctly.
"""
from pathlib import Path

import wx

HERE = Path(__file__).resolve().parent
OUT = HERE / "images"

APP = {
    "glyph": "ಶಾ",                       # the letter of the program icon
    "names": ["Sharada Reader", "ಶಾರದಾ ರೀಡರ್", "शारदा रीडर"],
    "tagline": "Accessible reader · OCR · Braille",
    "colour": (30, 78, 153),             # the blue of the program icon
}


def _font(size, bold=True):
    return wx.Font(size, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                   wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL, faceName="Nirmala UI")


def _centred(dc, text, font, y, width):
    dc.SetFont(font)
    w, h = dc.GetTextExtent(text)
    while w > width * 0.9 and font.GetPointSize() > 10:      # shrink a long name to fit
        font.SetPointSize(int(font.GetPointSize() * 0.92))
        dc.SetFont(font)
        w, h = dc.GetTextExtent(text)
    dc.DrawText(text, (width - w) // 2, y)
    return h


def _canvas(w, h):
    bmp = wx.Bitmap(w, h, 24)
    dc = wx.MemoryDC(bmp)
    dc.SetBackground(wx.Brush(wx.Colour(*APP["colour"])))
    dc.Clear()
    dc.SetTextForeground(wx.WHITE)
    return bmp, dc


def box_art(size=2160):
    bmp, dc = _canvas(size, size)
    font = _font(int(size * 0.30))
    dc.SetFont(font)
    w, h = dc.GetTextExtent(APP["glyph"])
    dc.DrawText(APP["glyph"], (size - w) // 2, (size - h) // 2 - size // 40)
    dc.SelectObject(wx.NullBitmap)
    return bmp


def poster(w=1440, h=2160):
    bmp, dc = _canvas(w, h)
    font = _font(int(w * 0.24))
    dc.SetFont(font)
    gw, gh = dc.GetTextExtent(APP["glyph"])
    y = int(h * 0.16)
    dc.DrawText(APP["glyph"], (w - gw) // 2, y)
    y += gh + int(h * 0.05)
    for i, name in enumerate(APP["names"]):
        y += _centred(dc, name, _font(int(w * (0.060 if i == 0 else 0.048)), bold=i == 0), y, w) + int(h * 0.02)
    y += int(h * 0.03)
    _centred(dc, APP["tagline"], _font(int(w * 0.034), bold=False), y, w)
    dc.SelectObject(wx.NullBitmap)
    return bmp


def main():
    app = wx.App(False)  # noqa: F841
    OUT.mkdir(exist_ok=True)
    box_art().SaveFile(str(OUT / "box-art-1x1-2160.png"), wx.BITMAP_TYPE_PNG)
    poster().SaveFile(str(OUT / "poster-art-2x3-1440x2160.png"), wx.BITMAP_TYPE_PNG)
    print("written:", *sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
