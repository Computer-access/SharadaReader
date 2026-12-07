"""Makes dist\\SharadaReader-<version>.msix for the Microsoft Store from dist\\SharadaReader
(the PyInstaller program that installer.cmd makes). The Store signs the package itself, so no
code-signing certificate is needed.

    .venv\\Scripts\\python installer\\msix\\make_msix.py [--dist dist\\SharadaReader] [--layout-only]

The package identity comes from Partner Center (the product's Product identity page), given as
environment variables (on GitHub: Settings, Secrets and variables, Actions, Variables):
    MSIX_IDENTITY_NAME          Package/Identity/Name
    MSIX_PUBLISHER              Package/Identity/Publisher (CN=...)
    MSIX_PUBLISHER_DISPLAY_NAME Package/Properties/PublisherDisplayName
Without them a test package is made (its name ends in -test.msix); the Store refuses it.

makeappx.exe comes with the Windows SDK (it is on GitHub's Windows build machines). Without it,
--layout-only (or a missing makeappx) leaves the package folder build\\msix\\layout, which
"Add-AppxPackage -Register build\\msix\\layout\\AppxManifest.xml" can try out in Developer Mode.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

TEST_IDENTITY = ("ComputerAccess.SharadaReader.Test", "CN=SharadaReaderTest", "Computer Access group")
# extra files of the program folder, as the setup program installs them (sharadareader.nsi)
EXTRAS = [("docs/user_manual.html", "docs/user_manual.html"), ("lib/README.txt", "lib/README.txt"),
          ("lib/nvdaControllerClient64.dll", "lib/nvdaControllerClient64.dll"),
          ("samples/sample.txt", "samples/sample.txt"), ("samples/sample.pdf", "samples/sample.pdf"),
          ("samples/sample_indic.pdf", "samples/sample_indic.pdf"),
          ("README.md", "README.md"), ("LICENSE", "LICENSE.txt"),
          ("installer/liblouis-README.txt", "data/liblouis/README.txt")]
# Names an MSIX package keeps for itself (it is an OPC zip, like a .docx). A payload file with one of
# these names makes makeappx stop with 0x8007007b. python-docx ships an unpacked template folder
# with a [Content_Types].xml in it; the program only uses templates\default.docx.
RESERVED_NAMES = {"[content_types].xml", "appxblockmap.xml", "appxsignature.p7x", "appxmanifest.xml"}
UNUSED_FOLDERS = ["_internal/docx/templates/default-docx-template"]
# (file name, width, height)
ASSETS = [("StoreLogo.png", 50, 50), ("Square44x44Logo.png", 44, 44),
          ("Square150x150Logo.png", 150, 150), ("Wide310x150Logo.png", 310, 150)]


def package_version() -> str:
    """config.APP_VERSION 3.1.0 -> 3.1.0.0 (the Store needs four parts, the last one 0)."""
    from sharadareader.config import APP_VERSION
    parts = [int(p) for p in APP_VERSION.split(".")[:3]]
    return ".".join(str(p) for p in parts + [0] * (4 - len(parts)))


def identity() -> tuple[tuple[str, str, str], bool]:
    values = tuple(os.environ.get(k, "").strip() for k in
                   ("MSIX_IDENTITY_NAME", "MSIX_PUBLISHER", "MSIX_PUBLISHER_DISPLAY_NAME"))
    if all(values):
        return values, False
    return TEST_IDENTITY, True


def file_types() -> tuple[list[str], list[str]]:
    from sharadareader.associations import OPEN_WITH
    docs = [e for key in ("pdf", "word", "rtf", "text", "markdown", "html") for e in OPEN_WITH.get(key, [])]
    return docs, list(OPEN_WITH.get("image", []))


def manifest(name: str, publisher: str, display: str, version: str) -> str:
    docs, images = file_types()

    def types(exts):
        return "\n".join(f"              <uap:FileType>{escape(e.lower())}</uap:FileType>" for e in exts)
    text = (Path(__file__).with_name("AppxManifest.xml.in")).read_text("utf-8")
    text = re.sub(r"<!--.*?-->\s*", "", text, count=1, flags=re.S)   # the notes for maintainers
    for key, value in (("{IDENTITY_NAME}", escape(name, {'"': "&quot;"})),
                       ("{PUBLISHER}", escape(publisher, {'"': "&quot;"})),
                       ("{PUBLISHER_DISPLAY_NAME}", escape(display)), ("{VERSION}", version),
                       ("{FILE_TYPES_DOCUMENTS}", types(docs)), ("{FILE_TYPES_IMAGES}", types(images))):
        text = text.replace(key, value)
    ElementTree.fromstring(text.encode("utf-8"))          # well-formed, or stop here
    if re.search(r"\{[A-Z_]+\}", text):
        raise SystemExit("A placeholder of AppxManifest.xml.in was not filled in.")
    return text


def make_assets(target: Path):
    """The tiles and the Store logo, from the Store box art (the blue square with ಶಾ)."""
    from PIL import Image
    art = Image.open(ROOT / "store" / "images" / "box-art-1x1-2160.png").convert("RGB")
    background = art.getpixel((5, 5))
    target.mkdir(parents=True, exist_ok=True)
    for name, w, h in ASSETS:
        side = min(w, h)
        img = Image.new("RGB", (w, h), background)
        img.paste(art.resize((side, side), Image.LANCZOS), ((w - side) // 2, (h - side) // 2))
        img.save(target / name)


def find_makeappx() -> Path | None:
    base = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "bin"
    found = sorted(base.glob("10.*/x64/makeappx.exe"), key=lambda p: [int(x) for x in p.parent.parent.name.split(".")])
    return found[-1] if found else None


def clean_payload(layout: Path) -> list[str]:
    """Removes what makeappx refuses: unused folders, and files with a name the package itself uses.
    Returns what was removed (printed in the build log)."""
    removed = []
    for rel in UNUSED_FOLDERS:
        folder = layout / rel
        if folder.is_dir():
            shutil.rmtree(folder)
            removed.append(f"left out the unused folder {rel}")
    for path in sorted(layout.rglob("*")):
        if path.is_file() and path.name.lower() in RESERVED_NAMES and path.parent != layout:
            path.unlink()
            removed.append(f"left out {path.relative_to(layout)} (a name the package uses itself)")
    return removed


def build_layout(dist: Path, layout: Path, name: str, publisher: str, display: str) -> Path:
    if not (dist / "SharadaReader.exe").is_file():
        raise SystemExit(f"{dist}\\SharadaReader.exe is missing: run installer.cmd (PyInstaller) first.")
    if layout.exists():
        shutil.rmtree(layout)
    shutil.copytree(dist, layout)
    for src, dst in EXTRAS:
        s = ROOT / src
        if s.is_file():
            (layout / dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, layout / dst)
    louis = ROOT / "data" / "liblouis"
    if (louis / "liblouis.dll").is_file():
        shutil.copy2(louis / "liblouis.dll", layout / "data" / "liblouis" / "liblouis.dll")
        shutil.copytree(louis / "tables", layout / "data" / "liblouis" / "tables", dirs_exist_ok=True)
    else:
        print("note: data\\liblouis is missing: the package has no braille translator")
    for problem in clean_payload(layout):
        print(f"note: {problem}")
    make_assets(layout / "Assets")
    (layout / "AppxManifest.xml").write_text(manifest(name, publisher, display, package_version()), "utf-8")
    return layout


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dist", default=str(ROOT / "dist" / "SharadaReader"))
    ap.add_argument("--layout", default=str(ROOT / "build" / "msix" / "layout"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--layout-only", action="store_true")
    a = ap.parse_args(argv)
    (name, publisher, display), test = identity()
    if test:
        print("note: MSIX_IDENTITY_NAME, MSIX_PUBLISHER and MSIX_PUBLISHER_DISPLAY_NAME are not set: "
              "making a TEST package, which the Store does not accept")
    layout = build_layout(Path(a.dist), Path(a.layout), name, publisher, display)
    print(f"[ok] package folder {layout}")
    if a.layout_only:
        return 0
    tool = find_makeappx()
    if tool is None:
        print("note: makeappx.exe (Windows SDK) not found: only the package folder was made")
        return 0
    out = Path(a.out) / f"SharadaReader-{package_version()[:-2]}{'-test' if test else ''}.msix"
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([str(tool), "pack", "/o", "/h", "SHA256", "/d", str(layout), "/p", str(out)])
    if r.returncode:
        print("[ERROR] makeappx failed")
        return r.returncode
    print(f"[ok] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
