"""Teach Tesseract from the user's corrections (fine-tuning of the LSTM model).

1. collect: a page is cut into line images with what OCR read on each line; the user
   corrects the lines one by one (a plain text field, so a screen reader reads it) and
   every corrected line is kept as <n>.png + <n>.gt.txt in <data>\\training\\<lang>.
2. train: lstmtraining fine-tunes <lang>.traineddata ("best" models only) on those lines and
   writes <lang>_trained.traineddata next to the other language data.
3. OCR then uses <lang>_trained instead of <lang> while "Use my trained models" is on.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Callable, Optional

from ..config import portable_dir, tessdata_dir
from .base import OcrCancelled, OcrError, run_process

log = logging.getLogger(__name__)
from .base import bg_flags  # no window; priority of OCR settings, Performance
SUFFIX = "_trained"

LSTM_TRAIN_CONFIG = """file_type .bl
textord_fast_pitch_test T
tessedit_zero_rejection T
tessedit_minimal_rejection F
tessedit_write_rep_codes F
edges_children_fix F
edges_childarea 0.65
edges_boxarea 0.9
tessedit_train_line_recognizer T
textord_no_rejects T
tessedit_init_config_only T
"""


def training_dir(lang: str) -> Path:
    d = portable_dir() / "training" / lang
    d.mkdir(parents=True, exist_ok=True)
    return d


def trained_name(lang: str) -> str:
    return lang + SUFFIX


def samples(lang: str) -> list[Path]:
    """Corrected line images of a language (those with a .gt.txt)."""
    d = portable_dir() / "training" / lang
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob("*.png") if (d / (p.stem + ".gt.txt")).exists())


def languages_with_samples() -> dict[str, int]:
    root = portable_dir() / "training"
    if not root.is_dir():
        return {}
    return {d.name: len(samples(d.name)) for d in sorted(root.iterdir())
            if d.is_dir() and samples(d.name)}


def tool(exe: str, name: str) -> Optional[str]:
    p = Path(exe).parent / f"{name}.exe"
    return str(p) if p.exists() else shutil.which(name)


# ----------------------------------------------------------------------
# 1. lines of a page
# ----------------------------------------------------------------------
def page_lines(engine, image, lang: str) -> list[tuple[object, str]]:
    """[(line image, text OCR read)] of a page image, top to bottom."""
    from .preprocess import prepare
    from .tesseract import models_for
    exe = engine.exe()
    if not exe:
        raise OcrError("Tesseract is not installed.")
    img = prepare(image, engine.ocr) if engine.wants_preprocessing() else image
    models = models_for([lang], engine.use_scripts())
    tessdata = engine._tessdata_for(exe, models)
    work = tempfile.mkdtemp(prefix="sharadareader_lines_")
    try:
        png = os.path.join(work, "page.png")
        img.save(png, "PNG")
        cmd = [exe, png, os.path.join(work, "out"), "-l", "+".join(models), "--oem", "1",
               "--psm", str(int(engine.ocr.get("psm", 3))), "-c", "tessedit_create_tsv=1"]
        env = dict(os.environ)
        if tessdata:
            cmd[3:3] = ["--tessdata-dir", str(tessdata)]
            env.pop("TESSDATA_PREFIX", None)
        r = run_process(cmd, engine.cancel, 600, env)

        if r.returncode != 0:
            raise OcrError("Tesseract failed: " + r.stderr.decode("utf-8", "replace")[:300])
        rows = Path(work, "out.tsv").read_text("utf-8", "replace").splitlines()[1:]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines: dict = {}
    for row in rows:
        f = row.split("\t")
        if len(f) < 12:
            continue
        key = tuple(f[1:5])                       # page, block, paragraph, line
        left, top, w, h = (int(x) for x in f[6:10])
        if f[0] == "4":
            lines[key] = {"box": (left, top, left + w, top + h), "words": []}
        elif f[0] == "5" and key in lines and f[11].strip():
            lines[key]["words"].append(f[11].strip())
    out = []
    gray = img.convert("L")
    for ln in lines.values():
        text = " ".join(ln["words"])
        x0, y0, x1, y1 = ln["box"]
        if not text or x1 - x0 < 20 or y1 - y0 < 8:
            continue
        pad = max(4, (y1 - y0) // 6)
        crop = gray.crop((max(0, x0 - pad), max(0, y0 - pad), min(gray.width, x1 + pad),
                          min(gray.height, y1 + pad)))
        out.append((crop, unicodedata.normalize("NFC", text)))
    return out


def save_sample(lang: str, image, text: str) -> Path:
    d = training_dir(lang)
    nums = [int(m.group(1)) for p in d.glob("*.png") if (m := re.match(r"(\d+)$", p.stem))]
    n = max(nums, default=0) + 1
    png = d / f"{n:05d}.png"
    image.save(png, "PNG")
    (d / f"{n:05d}.gt.txt").write_text(unicodedata.normalize("NFC", text.strip()) + "\n", "utf-8",
                                       newline="\n")
    return png


def delete_samples(lang: str):
    shutil.rmtree(portable_dir() / "training" / lang, ignore_errors=True)


# ----------------------------------------------------------------------
# 2. training
# ----------------------------------------------------------------------
def _run(cmd: list[str], cancel: Optional[threading.Event], on_line=None, cwd=None) -> str:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd,
                            stdin=subprocess.DEVNULL, creationflags=bg_flags())
    if cancel is not None:                      # Stop: end the program at once, not at its
        def watch():                            # next line of output
            while proc.poll() is None:
                if cancel.wait(0.3):
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return
        threading.Thread(target=watch, daemon=True).start()
    out = []
    with proc.stdout:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            out.append(line)
            if on_line:
                on_line(line)
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                raise OcrCancelled("training cancelled")
    proc.wait()
    if cancel is not None and cancel.is_set():
        raise OcrCancelled("training stopped")
    if proc.returncode != 0:
        raise OcrError(f"{Path(cmd[0]).stem} failed:\n" + "\n".join(out[-8:]))
    return "\n".join(out)


def iterations_for(count: int, level: str = "normal") -> int:
    factor = {"quick": 20, "normal": 40, "thorough": 80}.get(level, 40)
    return max(200, min(5000, count * factor))


def train(exe: str, lang: str, level: str = "normal",
          progress: Optional[Callable[[int, int, str], None]] = None,
          cancel: Optional[threading.Event] = None) -> Path:
    """Fine-tune <lang> on the corrected lines; returns the new traineddata file."""
    lstmtraining = tool(exe, "lstmtraining")
    combine = tool(exe, "combine_tessdata")
    if not lstmtraining or not combine:
        raise OcrError("The Tesseract training tools (lstmtraining, combine_tessdata) are "
                       "missing. Download Tesseract again in OCR settings, Tesseract.")
    from .tesseract import other_tessdata
    base = next((d / f"{lang}.traineddata" for d in [tessdata_dir()] + other_tessdata(exe)
                 if (d / f"{lang}.traineddata").exists()), None)
    if not base:
        raise OcrError(f"The language data '{lang}' is not installed.")
    lines = samples(lang)
    if len(lines) < 10:
        raise OcrError(f"At least 10 corrected lines are needed; there are {len(lines)}.")
    say = progress or (lambda *a: None)
    work = training_dir(lang) / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    config = work / "lstm.train"
    config.write_text(LSTM_TRAIN_CONFIG, "ascii", newline="\n")

    # line images -> .lstmf
    lstmf = []
    for i, png in enumerate(lines):
        if cancel is not None and cancel.is_set():
            raise OcrCancelled("training cancelled")
        say(i, len(lines), "Preparing the corrected lines")
        from PIL import Image
        with Image.open(png) as im:
            w, h = im.size
        text = (png.parent / (png.stem + ".gt.txt")).read_text("utf-8").strip()
        stem = work / png.stem
        shutil.copy2(png, stem.with_suffix(".png"))
        stem.with_suffix(".box").write_text(f"WordStr 0 0 {w} {h} 0 #{text}\n\t 0 0 {w} {h} 0\n",
                                            "utf-8", newline="\n")   # Tesseract reads LF only
        _run([exe, str(stem.with_suffix(".png")), str(stem), "--psm", "13", "-l", lang,
              "--tessdata-dir", str(base.parent), str(config)], cancel)
        if stem.with_suffix(".lstmf").exists():
            lstmf.append(stem.with_suffix(".lstmf"))
    if len(lstmf) < 5:
        raise OcrError("Tesseract could not prepare the corrected lines for training.")
    listfile = work / "list.txt"
    listfile.write_text("\n".join(str(p) for p in lstmf) + "\n", "utf-8", newline="\n")

    # the network of the base model ("best" models only: "fast" ones cannot be trained)
    lstm = work / f"{lang}.lstm"
    _run([combine, "-e", str(base), str(lstm)], cancel)
    if not lstm.exists() or lstm.stat().st_size < 1000:
        raise OcrError("The installed language data cannot be trained. Choose 'Best' data "
                       "quality in OCR settings, Tesseract, and download the language again.")

    total = iterations_for(len(lstmf), level)
    rx = re.compile(r"At iteration (\d+)/(\d+)/(\d+)")

    def on_line(line):
        m = rx.search(line)
        if m:
            say(min(int(m.group(2)), total), total, "Training")

    say(0, total, "Training")
    out = work / "model"
    _run([lstmtraining, "--model_output", str(out), "--continue_from", str(lstm),
          "--traineddata", str(base), "--train_listfile", str(listfile),
          "--max_iterations", str(total), "--target_error_rate", "0.5"], cancel, on_line)
    checkpoint = work / "model_checkpoint"
    if not checkpoint.exists():
        raise OcrError("Training did not produce a model.")
    result = tessdata_dir() / f"{trained_name(lang)}.traineddata"
    tmp = result.with_suffix(".tmp")
    _run([lstmtraining, "--stop_training", "--continue_from", str(checkpoint),
          "--traineddata", str(base), "--model_output", str(tmp)], cancel)
    os.replace(tmp, result)
    shutil.rmtree(work, ignore_errors=True)
    log.info("trained %s from %d lines, %d iterations", result, len(lstmf), total)
    return result


def trained_models() -> list[str]:
    return sorted(p.stem[:-len(SUFFIX)] for p in tessdata_dir().glob(f"*{SUFFIX}.traineddata"))


def delete_trained(lang: str):
    (tessdata_dir() / f"{trained_name(lang)}.traineddata").unlink(missing_ok=True)
