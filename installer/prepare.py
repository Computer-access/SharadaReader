"""Prepares the installer build (run by installer.cmd):
  - draws installer\\sharadareader.ico (Kannada letter SHA on blue)
  - writes build\\version_info.txt (Windows version resource for SharadaReader.exe)
  - writes build\\version.cmd ("set SHARADA_VERSION=3.0.0") for installer.cmd
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from sharadareader.config import APP_NAME, APP_VERSION  # noqa: E402


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), max(2, size // 6), fill=(22, 74, 140, 255))
    font = None
    for name in ("Nirmala.ttc", "Nirmala.ttf"):
        try:
            font = ImageFont.truetype(name, int(size * 0.72))
            break
        except OSError:
            continue
    text = "ಶಾ" if font else "S"         # Kannada "SHA" of Sharada
    font = font or ImageFont.load_default()
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1]), text, font=font,
           fill=(255, 255, 255, 255))
    return img


def version_tuple() -> tuple:
    parts = [int(p) for p in APP_VERSION.split(".") if p.isdigit()]
    return tuple((parts + [0, 0, 0, 0])[:4])


VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{name}'),
      StringStruct('FileDescription', '{name} - accessible document reader'),
      StringStruct('FileVersion', '{s}'),
      StringStruct('InternalName', 'SharadaReader'),
      StringStruct('OriginalFilename', 'SharadaReader.exe'),
      StringStruct('ProductName', '{name}'),
      StringStruct('ProductVersion', '{s}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main():
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    draw(256).save(HERE / "sharadareader.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    (build / "version_info.txt").write_text(
        VERSION_INFO.format(v=version_tuple(), s=APP_VERSION, name=APP_NAME), "utf-8")
    (build / "version.cmd").write_text(f"set SHARADA_VERSION={APP_VERSION}\r\n", "ascii")
    print(f"[ok] icon and version information ({APP_NAME} {APP_VERSION})")


if __name__ == "__main__":
    main()
