# PyInstaller recipe for SharadaReader.exe (one folder: SharadaReader.exe + _internal\).
# Used by installer.cmd:  python -m PyInstaller installer\sharadareader.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "installer" / "sharadareader_main.py")],
    pathex=[str(ROOT)],
    # wx DLLs with WebView2Loader.dll next to the wx webview DLL: the document view (Edge)
    binaries=[(str(ROOT / "build" / "sharada_native.dll"), "sharadareader")] +
             collect_dynamic_libs("wx"),
    datas=[(str(ROOT / "sharadareader" / "ocr" / "winocr.ps1"), "sharadareader/ocr"),
           (str(ROOT / "sharadareader" / "camera.ps1"), "sharadareader"),
           (str(ROOT / "sharadareader" / "onecore_tts.ps1"), "sharadareader"),
           (str(ROOT / "sharadareader" / "locale" / "*.json"), "sharadareader/locale")],
    hiddenimports=["win32com.client", "win32gui", "pythoncom", "pywintypes",
                   "sharadareader.app", "sharadareader.dialogs", "sharadareader.docview",
                   "sharadareader.ocrstore", "sharadareader.convert", "sharadareader.convertdlg",
                   "sharadareader.translit", "sharadareader.winfocus",
                   "sharadareader.watchdog", "sharadareader.online_tts", "wx.html2", "wx.adv", "lameenc"],
    excludes=["tkinter", "numpy", "fitz", "anthropic", "PyInstaller", "setuptools", "pip", "pydoc_data",
              "test", "lib2to3", "idlelib", "accessible_output2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SharadaReader",
    icon=str(ROOT / "installer" / "sharadareader.ico"),
    version=str(ROOT / "build" / "version_info.txt"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SharadaReader")
