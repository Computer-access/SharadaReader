"""List every interface text that goes through the translation layer (for translators).

    .venv\\Scripts\\python tools\\collect_texts.py [out.txt]

Builds the main window and every dialog (without showing them) and writes the English
texts, one per line. Compare with sharadareader\\locale\\kn.json to find what is missing.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build" / "texts.txt")
os.environ["SHARADA_HOME"] = tempfile.mkdtemp(prefix="sharada_texts_")
os.environ["SHARADA_I18N_COLLECT"] = str(out)

import wx  # noqa: E402

from sharadareader import i18n  # noqa: E402

app = wx.App(False)
i18n.install("en")
from sharadareader.config import Config  # noqa: E402
from sharadareader.app import MainFrame  # noqa: E402
from sharadareader import dialogs, braille  # noqa: E402
from PIL import Image  # noqa: E402

cfg = Config()
frame = MainFrame(cfg)
for dlg in (dialogs.OcrConfigDialog(frame, cfg), dialogs.PreferencesDialog(frame, cfg, ["V"]),
            dialogs.BrailleDialog(frame, cfg, 1), dialogs.FindDialog(frame, dialogs.FindState(), True),
            dialogs.FindDialog(frame, dialogs.FindState(), False),
            dialogs.OcrPagesDialog(frame, 5, 0, "Tesseract"), dialogs.WebSearchDialog(frame, cfg),
            dialogs.FeedbackDialog(frame, cfg, "x.log"), dialogs.LanguagesDialog(frame, None, True),
            dialogs.ElementsDialog(frame, lambda k, w: [], "H"),
            dialogs.TrainingLinesDialog(frame, [(Image.new("L", (100, 30), 255), "x")], "Kannada",
                                        lambda i, t: None, lambda *a: None),
            dialogs.ProgressWindow(frame, "Recognising text (OCR)", "Working")):
    dlg.Destroy()
for k, label, _ in braille.QUICK_CHOICES:
    i18n.tr(label)
frame.Destroy()
for _ in range(5):
    wx.Yield()
app.Destroy()
Path(out).parent.mkdir(parents=True, exist_ok=True)
Path(out).write_text("\n".join(i18n.collected()), "utf-8")
print(len(i18n.collected()), "texts written to", out)
