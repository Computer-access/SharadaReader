"""Measure OCR accuracy (character error rate) for Indian languages.

    .venv\\Scripts\\python tools\\indic_ocr_benchmark.py

Renders paragraphs in Sanskrit, Hindi, Kannada, Telugu, Malayalam and Tamil as a
clean page and as a poor "scan" (tilt, blur, noise, grey paper, JPEG), runs them
through Sharada Reader's real OCR pipeline and prints the error rate of:
  baseline  - plain language model, no denoise, no Indic purification
  language  - the language chosen explicitly (paired with its script model)
  auto      - automatic script detection
Uses the language data in the data\\tessdata folder (or SHARADA_TESSDATA).
"""
from __future__ import annotations

import copy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import wx  # noqa: E402

from indic_samples import SAMPLES, cer, degrade, render  # noqa: E402
from sharadareader import native  # noqa: E402
from sharadareader.config import Config  # noqa: E402
from sharadareader.document import parse  # noqa: E402
from sharadareader.ocr import TesseractEngine, recognize_image  # noqa: E402


class _Cfg:
    def __init__(self, data):
        self.data = data

    def __getitem__(self, k):
        return self.data[k]


def configured(base: Config, **ocr) -> _Cfg:
    data = copy.deepcopy(base.data)
    data["ocr"].update(ocr)
    return _Cfg(data)


def baseline_text(cfg, engine, image) -> str:
    """Old pipeline: no denoise, no script model, no Indic purification."""
    from sharadareader.ocr.preprocess import prepare
    text = engine.recognize(prepare(image, cfg["ocr"]))
    lib = native.lib()
    return " ".join(b.plain() for b in parse(lib.analyze_text(lib.clean_ocr_text(text), 31)))


def main():
    app = wx.App(False)
    base = Config(Path(ROOT / "build" / "bench-config.json"))
    totals: dict[str, list[float]] = {}
    print(f"{'language':10} {'image':5} {'baseline':>9} {'language':>9} {'auto':>9}  auto detected")
    for code, (name, truth) in SAMPLES.items():
        page = render(truth)
        for cond, img in (("clean", page), ("scan", degrade(page))):
            row = []
            old = configured(base, languages=[code], use_script_models=False, denoise=False)
            row.append(cer(truth, baseline_text(old, TesseractEngine(old), img)))
            lang_cfg = configured(base, languages=[code],
                                  devanagari_language="san" if code == "san" else "hin")
            row.append(cer(truth, " ".join(b.plain() for b in recognize_image(
                img, lang_cfg, TesseractEngine(lang_cfg)))))
            auto_cfg = configured(base, languages=["auto"], devanagari_language="auto")
            eng = TesseractEngine(auto_cfg)
            t0 = time.time()
            row.append(cer(truth, " ".join(b.plain() for b in recognize_image(img, auto_cfg, eng))))
            secs = time.time() - t0
            for k, v in zip(("baseline", "language", "auto"), row):
                totals.setdefault(k, []).append(v)
            print(f"{name:10} {cond:5} {row[0]:9.2%} {row[1]:9.2%} {row[2]:9.2%}  "
                  f"{'+'.join(eng.last_models)} ({secs:.1f}s)", flush=True)
    print("-" * 70)
    print(f"{'average':16} " + " ".join(f"{sum(v) / len(v):9.2%}" for v in totals.values()))
    app.Destroy()


if __name__ == "__main__":
    main()
