"""TEMPORARY: the document view reads lists back as they were."""
import os, sys, time, tempfile, traceback, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
threading.Timer(100, lambda: (print("TIMEOUT", flush=True), os._exit(0))).start()
import wx
from sharadareader import app as A, importers
from sharadareader.config import Config
from sharadareader.richhtml import blocks_to_html
T = Path(tempfile.mkdtemp())
cfg = Config(T / "c.json")
app = wx.App()
f = A.MainFrame(cfg); f.Show()
f.speaker.announce = lambda m, i=True: print("SAID", m[:100])
def run():
    try:
        p = T / "a.md"
        p.write_text("1. one\n2. two\n    - deep\n    - deeper **b** x\n3. three\n\nChoose\n\n4. four\n5. five\n\n- dot\n- dot2\n\nEnd\n\n1. new\n", "utf-8")
        f.open_path(str(p))
        a = [(b.kind, b.text, b.level, b.flags & 8, b.number) for q in f.doc.pages for b in q.blocks]
        print("ENTER", f.enter_doc_mode())
        b = [(b.kind, b.text, b.level, b.flags & 8, b.number) for b in f.docview.blocks()]
        print("SAME" if a == b else f"DIFFERENT\n{a}\n{b}")
        f.docview.dirty = True
        f.docview.call("edit", "insert", "X")
        print("SAVE", f.save()); print(p.read_text("utf-8"))
        big = T / "big.md"
        big.write_text("".join(f"{i}. item {i}\n" for i in range(1, 8001)), "utf-8")
        f.docview.mark_clean(); f.doc.modified = False
        f.open_path(str(big))
        if not f.doc_mode: print("ENTER", f.enter_doc_mode())
        t = time.time(); n = f.docview.blocks(); print("BIG", len(n), [x.number for x in n[:3]], round(time.time() - t, 2), "s")
    except Exception:
        traceback.print_exc()
    sys.stdout.flush(); sys.stderr.flush(); os._exit(0)
wx.CallLater(500, run)
app.MainLoop()
