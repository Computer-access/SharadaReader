"""How long Sharada Reader takes to open files: makes large sample files and times them.

    .venv\\Scripts\\python tools\\open_speed.py [folder of the program] [--gui]

The folder is this project's own by default; another copy (an older version) can be given to
compare the two on the same files. --gui opens them in the real window as well and says how long
the window did not answer. The samples are made once, in %TEMP%\\sharada-open-speed.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SAMPLES = Path(tempfile.gettempdir()) / "sharada-open-speed"
WORDS = ("the quick reader opens long books and then goes on reading page after page until it is "
         "dark").split()
INDIAN = "ನಮಸ್ಕಾರ ಪುಸ್ತಕ ಓದುವುದು ಕನ್ನಡ संस्कृतम् ग्रन्थः पठति".split()


def sentence(n: int, words=WORDS) -> str:
    return " ".join(random.choice(words) for _ in range(n)) + "."


def make_texts(out: Path):
    both = WORDS + INDIAN
    files = {
        "paragraphs.txt": "\n\n".join(sentence(60, both) for _ in range(6000)),
        "no-blank-lines.txt": "\n".join(sentence(12, both) for _ in range(30000)),
        "table.csv": "\n".join(",".join(f"{random.random():.6f}" for _ in range(8)) for _ in range(20000)),
        "list.md": "\n".join("- " + sentence(9, both) for _ in range(15000)),
        "book.html": "<html><body>" + "".join(f"<p>{sentence(50, both)} <b>bold</b></p>"
                                                 for _ in range(6000)) + "</body></html>",
        "line-breaks.html": "<html><body>" + "<br>".join(sentence(12, both) for _ in range(3000)) +
                            "</body></html>",
    }
    for name, text in files.items():
        (out / name).write_text(text, "utf-8")
    import docx
    d = docx.Document()
    for i in range(4000):
        d.add_paragraph(sentence(40, both)).add_run(" bold").bold = True
    d.save(str(out / "book.docx"))


def make_pdfs(out: Path):
    import pymupdf
    a4 = (595, 842)

    def save(pdf, name):
        pdf.save(str(out / name), deflate=True)
        pdf.close()

    def body(page, lines=45, x=60, width=9):
        for k in range(lines):
            page.insert_text((x, 70 + k * 16), sentence(width), fontsize=11)

    book = pymupdf.open()
    for i in range(1500):
        body(book.new_page(width=a4[0], height=a4[1]), 40)
    book.set_page_labels([{"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                          {"startpage": 16, "prefix": "", "style": "D", "firstpagenum": 1}])
    save(book, "book-1500-pages.pdf")

    boxes = pymupdf.open()                       # bordered tables on every page
    for i in range(30):
        page = boxes.new_page(width=a4[0], height=a4[1])
        for r in range(40):
            for c in range(8):
                rect = pymupdf.Rect(40 + c * 64, 60 + r * 18, 104 + c * 64, 78 + r * 18)
                page.draw_rect(rect, width=0.5)
                page.insert_text((rect.x0 + 3, rect.y1 - 5), f"r{r} c{c}", fontsize=8)
    save(boxes, "tables.pdf")

    art = pymupdf.open()                         # diagrams: many short lines and curves
    for i in range(10):
        page = art.new_page(width=a4[0], height=a4[1])
        shape = page.new_shape()
        for _ in range(6000):
            x, y = random.uniform(40, 550), random.uniform(400, 800)
            if random.random() < 0.5:
                shape.draw_line((x, y), (x + random.uniform(-9, 9), y + random.uniform(-9, 9)))
            else:
                shape.draw_line((x, y), (x + random.choice((-8, 8)), y))
        shape.finish(width=0.3)
        shape.commit()
        body(page, 18)
    save(art, "diagrams.pdf")

    grid = pymupdf.open()                        # graph paper, chart grids
    page = grid.new_page(width=a4[0], height=a4[1])
    shape = page.new_shape()
    for k in range(260):
        shape.draw_line((40 + k * 2, 400), (40 + k * 2, 800))
        if k < 200:
            shape.draw_line((40, 400 + k * 2), (558, 400 + k * 2))
    shape.finish(width=0.2)
    shape.commit()
    body(page, 18)
    save(grid, "graph-paper.pdf")

    from PIL import Image
    import io
    noise = Image.effect_noise((1240, 1754), 60).resize((2480, 3508))
    scans = pymupdf.open()
    for i in range(60):
        buf = io.BytesIO()
        noise.rotate(i, fillcolor=255).save(buf, "JPEG", quality=60)
        page = scans.new_page(width=a4[0], height=a4[1])
        page.insert_image(page.rect, stream=buf.getvalue())
    save(scans, "scanned-60-pages.pdf")


def samples() -> list[Path]:
    done = SAMPLES / "made-1"
    if not done.exists():
        random.seed(7)
        SAMPLES.mkdir(parents=True, exist_ok=True)
        make_texts(SAMPLES)
        make_pdfs(SAMPLES)
        done.write_text("")
    return sorted(p for p in SAMPLES.iterdir() if p.suffix)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    root = Path(args[0]).resolve() if args else HERE
    os.environ["SHARADA_HOME"] = tempfile.mkdtemp(prefix="sharada_speed_")
    sys.path.insert(0, str(root))
    files = samples()
    from sharadareader import config, importers
    cfg = config.Config(Path(os.environ["SHARADA_HOME"]) / "c.json")
    print(f"version {config.APP_VERSION} in {root}")
    print(f"{'file':24}{'MB':>7}{'pages':>7}{'open':>9}{'1st page':>10}{'2nd page':>10}{'largest':>10}")
    for f in files:
        t0 = time.perf_counter()
        doc = importers.load_document(str(f), cfg)
        t1 = time.perf_counter()
        first = doc.ensure_page(0)
        t2 = time.perf_counter()
        if doc.page_count > 1:
            doc.ensure_page(1)
        t3 = time.perf_counter()
        print(f"{f.name:24}{f.stat().st_size / 1e6:7.1f}{doc.page_count:7}{t1 - t0:8.2f}s{t2 - t1:9.2f}s"
              f"{t3 - t2:9.2f}s{len(first.text()):10}", flush=True)
        doc.close()
    if "--gui" in sys.argv:
        gui(cfg, files)


def gui(cfg, files):
    """Opens each file in the window. "stuck" is the longest time in which no event was handled:
    a screen reader gets no answer then, and Windows says "not responding" after 5 seconds."""
    import threading
    import wx
    from sharadareader.app import MainFrame
    app = wx.App(False)
    cfg["general"]["auto_ocr_empty_pages"] = False
    cfg["speech"]["use_screen_reader"] = False
    frame = MainFrame(cfg)
    frame.Show()
    beat = {"at": time.perf_counter(), "worst": 0.0}

    def tick(_evt=None):
        now = time.perf_counter()
        beat["worst"] = max(beat["worst"], now - beat["at"])
        beat["at"] = now

    timer = wx.Timer(frame)
    frame.Bind(wx.EVT_TIMER, tick, timer)
    timer.Start(20)

    def settle(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.Yield(True)
            time.sleep(0.005)

    settle(1)
    print(f"\n{'in the window':24}{'opened in':>11}{'stuck':>9}{'next page':>11}{'caret move':>12}")
    for f in files:
        tick()
        beat["worst"] = 0.0
        t0 = time.perf_counter()
        frame.open_path(str(f))
        t1 = time.perf_counter()
        settle(1.0)
        tick()
        stuck = beat["worst"]
        frame.go_to_page(1)
        t2 = time.perf_counter()
        settle(0.5)
        t3 = time.perf_counter()
        frame.view.set_caret(10)
        frame.update_status()
        t4 = time.perf_counter()
        print(f"{f.name:24}{t1 - t0:10.2f}s{stuck:8.2f}s{t2 - t1 - 1:10.2f}s{(t4 - t3) * 1000:10.0f}ms",
              flush=True)
    timer.Stop()
    frame.close_document()
    frame.Destroy()
    threading.Timer(20, os._exit, (0,)).start()
    app.Yield(True)
    os._exit(0)


if __name__ == "__main__":
    main()
