"""Temporary: random commands in the real window, checked against what the document holds."""
import os, random, sys, tempfile, time, traceback, logging
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
T = Path(tempfile.mkdtemp(prefix="fuzz_"))
os.environ["SHARADA_HOME"] = str(T / "home")
import wx
from sharadareader import app as A, exporters, importers
from sharadareader.config import Config
from sharadareader.document import HEADING, LIST_ITEM, PARAGRAPH, TABLE, Block
from sharadareader.editor import page_display_text
rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
app = wx.App(False)
said, errors = [], []
wx.MessageBox = lambda msg, *a, **k: said.append("BOX " + str(msg)) or wx.NO
for name in ("TextInfoDialog", "ChoiceListDialog"):
    pass
cfg = Config(T / "c.json")
cfg["speech"]["use_screen_reader"] = False
cfg["general"]["auto_ocr_empty_pages"] = False
cfg["ocr"]["ocr_next_page"] = False
W = "word ಕನ್ನಡ संस्कृतम् text 𝒳 many लिखित ಓದು lines reading book ॥".split()

def sent(n):
    return " ".join(rnd.choice(W) for _ in range(n)) + rnd.choice([".", "", " ।"])

def make(kind, n):
    p = T / f"d{n}.{kind}"
    if kind == "txt":
        s = "".join(sent(rnd.randint(1, 30)) + "\n" * rnd.choice([1, 1, 2, 2, 3, 5]) for _ in range(60))
        p.write_text(s, "utf-8")
    elif kind == "md":
        out = []
        for _ in range(50):
            k = rnd.random()
            out.append("## " + sent(3) if k < .15 else "- " + sent(5) if k < .3 else f"{rnd.randint(1,3)}. " + sent(4)
                       if k < .45 else "| a | b |\n| --- | --- |\n| " + sent(2) + " | c |" if k < .5 else
                       "**" + sent(2) + "** " + sent(9))
            if out[-1].startswith("- ") and rnd.random() < .4: out.append("    - " + sent(3))
            out.append(rnd.choice(["", "", "\n"]))
        p.write_text("\n".join(out), "utf-8")
    elif kind == "html":
        p.write_text("<body>" + "".join(rnd.choice(["<p>%s <i>it</i> x</p>", "<h2>%s</h2>", "<ul><li>%s</li><li>b</li></ul>",
            "<ol><li>%s</li><li>c</li></ol>", "<p>%s<br>line</p>", "<table><tr><td>%s</td><td>q</td></tr><tr><td>1</td><td>2</td></tr></table>"])
            % sent(8) for _ in range(50)), "utf-8")
    elif kind == "docx":
        import docx
        d = docx.Document()
        for _ in range(50):
            k = rnd.random()
            if k < .15: d.add_heading(sent(3), rnd.randint(1, 4))
            elif k < .3: d.add_paragraph(sent(4), style="List Number")
            elif k < .4: d.add_paragraph(sent(4), style="List Bullet")
            elif k < .6: d.add_paragraph("")
            else:
                q = d.add_paragraph(sent(8)); q.alignment = rnd.choice([None, None, 1, 2]); q.add_run(" bold").bold = True; q.add_run(" end\nnext")
        d.save(str(p))
    elif kind == "rtf":
        blocks = importers.load_document(str(make("docx", n + 1000)), cfg)
        exporters.export([q.blocks for q in blocks.pages], str(p), "rtf", "t", cfg)
    elif kind == "pdf":
        import pymupdf
        d = pymupdf.open()
        for i in range(8):
            pg = d.new_page()
            for k in range(rnd.randint(1, 30)):
                pg.insert_text((60, 70 + 18 * k), f"Line {k} of page {i} with more words{'' if k % 5 else '.'}", fontsize=11 if k else 18)
        d.save(str(p))
    return p

frame = A.MainFrame(cfg)
frame.Show()
frame.speaker.announce = lambda m, i=True: said.append(m)
class Grab(logging.Handler):
    def emit(self, r):
        if r.levelno >= logging.ERROR:
            errors.append("LOG " + self.format(r))
logging.getLogger().addHandler(Grab())

def sig(b):
    return (b.kind, tuple(map(tuple, b.rows)) if b.rows else b.text, b.gap, b.flags & 15, b.level, b.align if b.kind != TABLE else "", [list(r) for r in b.valid_runs()] if b.valid_runs() else None)

def check(what):
    f = frame
    if f.doc and not f.doc_mode and not f.view.placeholder and not f.view.is_modified():
        pg = f.doc.pages[f.page_index]
        want, have = page_display_text(pg.blocks), f.view.value()
        if want != have:
            errors.append(f"{what}: shown text differs from the page\n  want {want[:300]!r}\n  have {have[:300]!r}")
        back, _ = f.view.to_blocks()
        a, b = [sig(x) for x in pg.blocks], [sig(x) for x in back]
        for x, y in zip(a, b):
            if x != y and not (x[0] == TABLE) :
                x0 = x[:2] + (0 if x is a[0] else x[2],) + x[3:]
                if x0 != y:
                    errors.append(f"{what}: read back differently ({f.doc.kind})\n  page {x}\n  view {y}")
                    break
        if len(a) != len(b) and f.doc.kind != "txt":
            errors.append(f"{what}: {len(a)} blocks, read back {len(b)} ({f.doc.kind})")

def again(what):
    """After changes: the page read back, shown and read back once more is the same."""
    f = frame
    if f.doc and not f.doc_mode and not f.view.placeholder and f.view.is_modified():
        one, _ = f.view.to_blocks()
        a = [sig(x) for x in one]
        caret = f.view.caret()
        f.sync_page(); f.render_current(caret)
        two, _ = f.view.to_blocks()
        b = [sig(x) for x in two]
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y and i:
                errors.append(f"{what}: changes not kept ({f.doc.kind})\n  first {x}\n  then  {y}"); break
        else:
            if len(a) != len(b):
                errors.append(f"{what}: {len(a)} blocks then {len(b)} ({f.doc.kind})\n {a[-3:]}\n {b[-3:]}")

def step():
    f = frame
    op = rnd.choice(["next", "next", "find", "page", "bookmark", "nextbm", "zoom", "type", "enter", "heading", "bullet", "number",
                     "bold", "save", "wrap", "theme", "where", "bs", "undo", "reopen", "replace", "note"])
    if op == "next":
        f.next_element(rnd.choice([HEADING, LIST_ITEM, TABLE, PARAGRAPH]), rnd.random() < .4)
        blk = f.block_at_caret()
        if said and not said[-1].startswith("No ") and blk is None and not f.view.placeholder:
            errors.append(f"next: no block at the caret after {said[-1][:80]!r}")
    elif op == "find":
        f.find_state.text, f.find_state.all_pages, f.find_state.regex = rnd.choice(["reading", "ಕನ್ನಡ", "𝒳", "page"]), rnd.random() < .7, False
        n = len(said); f.find_next(rnd.random() < .3)
        a, b = f.view.selection(); got = f.view.value()[a:b]
        if got.lower() != f.find_state.text.lower() and not any("ot found" in s for s in said[n:]):
            errors.append(f"find: {f.find_state.text!r} selected {got!r}")
    elif op == "page": f.go_to_page(rnd.randrange(f.doc.page_count), rnd.choice([0, 50, 10**9]))
    elif op == "bookmark": f.on_toggle_bookmark(None)
    elif op == "nextbm": f.next_bookmark(rnd.random() < .5)
    elif op == "zoom": f.zoom(rnd.choice([2, -2, 0, 4]))
    elif op == "theme": f.on_next_theme(None)
    elif op == "where": f.on_where_am_i(None)
    elif op == "note": f.next_note(False)
    elif op == "wrap":
        it = f._items["Wrap long lines"]; it.Check(not it.IsChecked()); f.on_wrap(None)
    elif op == "undo": f._edit("undo")
    elif op == "reopen": f.doc.modified = False; f.view.mark_clean(); f.open_path(f.doc.path)
    elif not f.view.placeholder:
        v = f.view.value()
        f.view.set_caret(rnd.randint(0, len(v)))
        if op == "type": f.view.ctrl.WriteText(rnd.choice(["abc ", "ಕ", "x\ny", "𝒳"]))
        elif op == "enter":
            if not f.view.handle_enter(): f.view.ctrl.WriteText("\n")
        elif op == "heading": f._heading(rnd.randint(0, 6))
        elif op == "bullet": f.on_bullet(None)
        elif op == "number": f.on_numbered(None)
        elif op == "bold":
            a = rnd.randint(0, len(v)); f.view.select(a, min(len(v), a + 7)); f._char_style("bold")
        elif op == "bs":
            a = rnd.randint(0, len(v)); f.view.select(a, min(len(v), a + 5)); f._edit("cut")
        elif op == "replace":
            f.find_state.text, f.find_state.replace, f.find_state.all_pages = "lines", "LINES", True; f.replace_all()
        elif op == "save":
            f.sync_page()
            f.render_current(0)
            flat = [sig(b) for p in f.doc.pages for b in p.blocks or []]
            fmt = {"txt": "src-txt", "md": "src-md", "rtf": "src-rtf"}.get(f.doc.kind, "docx")
            out = T / ("out" + {"src-txt": ".txt", "src-md": ".md", "src-rtf": ".rtf", "docx": ".docx"}[fmt])
            cfg["export"]["include_page_breaks"] = False
            exporters.export([p.blocks or [] for p in f.doc.pages], str(out), fmt, "t", cfg, source=f.doc.source)
            d2 = importers.load_document(str(out), cfg)
            t1 = "".join("".join(b.plain().split()) for p in f.doc.pages for b in p.blocks or [])
            t2 = "".join("".join(b.plain().split()) for p in d2.pages for b in p.blocks or [])
            if t1 != t2 and not (fmt == "src-txt" and any(b.flags & 8 and b.kind == LIST_ITEM for p in f.doc.pages for b in p.blocks or [])):
                k = next((i for i, (x, y) in enumerate(zip(t1, t2)) if x != y), min(len(t1), len(t2)))
                errors.append(f"save {fmt}: text differs at {k}: {t1[k-20:k+30]!r} / {t2[k-20:k+30]!r}")
    return op

def run():
    n = 0
    end = time.time() + 150
    while time.time() < end and len(errors) < 25:
        kind = rnd.choice(["txt", "md", "html", "docx", "rtf", "pdf"])
        cfg["general"]["page_chars"] = rnd.choice([200, 500, 4000])
        if frame.doc:
            frame.view.mark_clean(); frame.doc.modified = False
        try:
            frame.open_path(str(make(kind, n)))
        except Exception:
            errors.append("OPEN " + traceback.format_exc()); continue
        check(f"open {kind}")
        trail = []
        for _ in range(25):
            n += 1
            try:
                trail.append(step())
                check(f"{kind} after {trail[-4:]}")
                if rnd.random() < .4: again(f"{kind} after {trail[-4:]}")
            except Exception:
                errors.append(f"{kind} {trail[-4:]} " + traceback.format_exc()[-700:])
            wx.Yield()
            if len(errors) > 25: break
    print(n, "steps,", len(errors), "errors")
    seen = set()
    for e in errors:
        key = e.split("\n")[0][:60]
        print("-----", e[:900].encode("utf-8", "replace").decode("utf-8"))
    sys.stdout.flush()
    os._exit(0)
wx.CallAfter(run)
app.MainLoop()
