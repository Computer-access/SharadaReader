"""Scanning pages with a camera (a webcam, a document camera, or a phone used as a webcam).

The camera system of Windows (Windows.Media.Capture) is used through camera.ps1, as Windows OCR is
used through ocr/winocr.ps1: nothing extra has to be installed. Each page is one photo; the pages of a
scan are kept in one multi-page TIFF file, which Sharada Reader opens like any image: the text is
recognised with the OCR settings of Preferences, Images.
"""
from __future__ import annotations

import datetime
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

SCRIPT = Path(__file__).with_name("camera.ps1")
NO_WINDOW = 0x08000000
LIST_TIMEOUT = 30          # seconds
CAPTURE_TIMEOUT = 60

# exit codes of camera.ps1
NO_CAMERA, NOT_ALLOWED, BUSY, NOT_SAVED = 2, 3, 4, 5
CAMERA_PRIVACY_PAGE = "ms-settings:privacy-webcam"


class CameraError(RuntimeError):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


@dataclass
class Camera:
    id: str
    name: str
    panel: str = ""        # front | back | "" (unknown, for example a USB camera)
    enabled: bool = True

    @property
    def label(self) -> str:
        where = {"front": " (front)", "back": " (back)"}.get(self.panel, "")
        return self.name + where


def _run(args: list[str], timeout: int) -> tuple[int, list[str]]:
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-File", str(SCRIPT), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           creationflags=NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired as exc:
        raise CameraError("The camera did not answer in time. Try again, or choose another "
                          "camera in Tools, Preferences, Images.", BUSY) from exc
    except OSError as exc:
        raise CameraError(f"Windows PowerShell could not be started: {exc}") from exc
    text = r.stdout.decode("utf-8", errors="replace")
    lines = [line.strip("\r") for line in text.splitlines() if line.strip()]
    if r.returncode:
        log.warning("camera.ps1 %s: exit %s, %s %s", args[:1], r.returncode, text.strip(),
                    r.stderr.decode("utf-8", errors="replace").strip()[-500:])
    return r.returncode, lines


def parse_list(lines: list[str]) -> list[Camera]:
    out = []
    for line in lines:
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] and parts[0] != "ERROR":
            out.append(Camera(id=parts[0], name=parts[1].strip() or "Camera",
                              panel=parts[2].strip() if len(parts) > 2 else "",
                              enabled=(parts[3].strip().lower() != "false") if len(parts) > 3 else True))
    return out


def list_cameras() -> list[Camera]:
    """The cameras connected now (an empty list when there is none)."""
    code, lines = _run(["-List"], LIST_TIMEOUT)
    if code:
        raise CameraError(_message(code, lines), code)
    return [c for c in parse_list(lines) if c.enabled]


def _message(code: int, lines: list[str]) -> str:
    if code == NO_CAMERA:
        return ("No camera was found. Connect a camera (a webcam, a document camera, or a phone "
                "used as a webcam), then try again.")
    if code == NOT_ALLOWED:
        return ("Windows does not let programs use the camera. In Windows Settings, Privacy and "
                "security, Camera, turn on Camera access and Let desktop apps access your camera.")
    if code == BUSY:
        return ("The camera could not be started. Close other programs that use the camera "
                "(video calls, the Camera app), then try again.")
    detail = next((line.split("\t", 1)[1] for line in reversed(lines) if line.startswith("ERROR\t")), "")
    return detail or "The camera did not take the photo."


def capture(out_path: str, device_id: str = "", settle_ms: int = 1500, max_width: int = 0) -> str:
    """Take one photo into out_path (JPEG). max_width: a quick, smaller test photo (for checking where
    the page is). Raises CameraError with a message for the user."""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    args = ["-Out", str(out_path), "-Settle", str(max(0, int(settle_ms)))]
    if device_id:
        args += ["-Device", device_id]
    if max_width:
        args += ["-MaxWidth", str(int(max_width))]
    code, lines = _run(args, CAPTURE_TIMEOUT + settle_ms // 1000)
    if code or not Path(out_path).is_file():
        raise CameraError(_message(code or NOT_SAVED, lines), code or NOT_SAVED)
    return str(out_path)


# ----------------------------------------------------------------------
# Where is the page? A check of a photo, said in words for people who cannot see the picture
# ----------------------------------------------------------------------
SIDES = ("left", "right", "top", "bottom")
TEST_WIDTH = 1280          # the quick test photos of Check the page and Guide me


@dataclass
class PageCheck:
    problems: list          # keys of PROBLEMS, the most important first
    cut: list               # sides of the picture where the page (or its text) is cut off
    page_share: float = 0.0  # how much of the picture the page fills (0..1)

    @property
    def ok(self) -> bool:
        return not self.problems

    def message(self, tr=lambda s: s) -> str:
        if self.ok:
            return tr("The whole page is visible and sharp. Ready to capture.")
        parts = []
        for key in self.problems:
            if key == "cut":
                sides = [tr(f"the {side}") for side in self.cut]
                where = sides[0] if len(sides) == 1 else ", ".join(sides[:-1]) + " " + tr("and") + " " + sides[-1]
                parts.append(tr(PROBLEMS["cut"]).format(sides=where))
            else:
                parts.append(tr(PROBLEMS[key]))
        return " ".join(parts)


PROBLEMS = {
    "dark": "Too dark. Turn on a light.",
    "no_page": "No page found. Put the page under the camera, on a darker surface if you can.",
    "cut": "The page is cut off at {sides} of the picture. Move it toward the middle, or move the camera "
           "a little farther away.",
    "small": "The page is small in the picture. Bring the camera closer, or move the page to the middle.",
    "glare": "Too much light or a reflection on the page. Move the light, or tilt the page a little.",
    "blurred": "The picture is blurred. Hold the page and the camera still.",
    "no_text": "No text found. Check that the printed side faces the camera.",
}


def _otsu(hist: list) -> int:
    """The grey level that best splits the picture into a light and a dark part."""
    total = sum(hist)
    sum_all = sum(i * c for i, c in enumerate(hist))
    best, best_t, w_b, sum_b = -1.0, 127, 0, 0
    for t in range(256):
        w_b += hist[t]
        if not w_b:
            continue
        w_f = total - w_b
        if not w_f:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, best_t = between, t
    return best_t


def _mean(hist: list, lo: int, hi: int) -> float:
    n = sum(hist[lo:hi + 1])
    return sum(i * hist[i] for i in range(lo, hi + 1)) / n if n else 0.0


def _cut_sides(box, w: int, h: int, margin: float = 0.02) -> list:
    x0, y0, x1, y1 = box
    out = []
    if x0 <= w * margin:
        out.append("left")
    if x1 >= w * (1 - margin):
        out.append("right")
    if y0 <= h * margin:
        out.append("top")
    if y1 >= h * (1 - margin):
        out.append("bottom")
    return out


def check_page(image) -> PageCheck:
    """Is a page fully and sharply in the picture? image: a path or a PIL image.
    The page is the light part of the picture (paper on a darker surface); when the page fills the
    picture or the surface is as light as the paper, the printed text is used instead: text that
    reaches an edge of the picture means the page goes beyond it."""
    from PIL import Image, ImageChops, ImageFilter, ImageOps
    img = Image.open(image) if isinstance(image, (str, Path)) else image
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:  # noqa: BLE001
        pass
    g = img.convert("L")
    g.thumbnail((480, 480))
    w, h = g.size
    n = w * h
    hist = g.histogram()
    mean = _mean(hist, 0, 255)
    if mean < 45:
        return PageCheck(["dark"], [])
    problems = []
    if sum(hist[253:]) / n > 0.30:
        problems.append("glare")

    t = _otsu(hist)
    contrast = _mean(hist, t + 1, 255) - _mean(hist, 0, t)
    light = g.point(lambda v: 255 if v > t else 0)
    # the page with its printed text filled in (closing), small light spots removed (opening)
    paper = light.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))
    paper = paper.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    share = paper.histogram()[255] / n
    paper_box = paper.getbbox()
    page_found = bool(paper_box) and contrast >= 60 and 0.01 <= share <= 0.93

    edges = g.filter(ImageFilter.FIND_EDGES)
    frame = Image.new("L", (w, h), 0)                 # the picture's own border is not an edge
    frame.paste(255, (3, 3, w - 3, h - 3))
    edges = ImageChops.multiply(edges, frame)
    detail = edges.point(lambda v: 255 if v > 40 else 0)
    # text: detail inside the page, away from the page's own border
    inside = Image.new("L", (w, h), 0 if page_found else 255)
    if page_found:
        x0, y0, x1, y1 = paper_box
        dx, dy = max(4, (x1 - x0) // 40), max(4, (y1 - y0) // 40)
        inside.paste(255, (x0 + dx, y0 + dy, max(x0 + dx + 1, x1 - dx), max(y0 + dy + 1, y1 - dy)))
        inside = ImageChops.multiply(inside, paper.filter(ImageFilter.MinFilter(5)))
    text = ImageChops.multiply(detail, inside)
    inside_n = max(1, inside.histogram()[255])
    text_share = text.histogram()[255] / inside_n
    text_box = text.getbbox()

    cut = []
    if page_found:
        cut = _cut_sides(paper_box, w, h)
        if not cut and share < 0.25:
            problems.append("small")
    elif contrast < 25 and text_box is None:
        return PageCheck(["no_page"] + problems, [], 0.0)
    if text_box and not page_found:
        cut = _cut_sides(text_box, w, h, margin=0.01)
    if text_box is None or text_share < 0.002:
        # very blurred letters leave only soft edges; a blank page has none
        soft = ImageChops.multiply(edges.point(lambda v: 255 if v > 10 else 0), inside)
        problems.append("blurred" if soft.histogram()[255] / inside_n > 0.02 else "no_text")
    else:
        strong = edges.crop(text_box).histogram()
        total, seen, top = sum(strong), 0, 0
        for level in range(255, -1, -1):            # the edge strength of the sharpest 1 %
            seen += strong[level]
            if seen >= total * 0.01:
                top = level
                break
        if top < 70:
            problems.append("blurred")
    if cut:
        problems.insert(0, "cut")
    return PageCheck(problems, cut, share if page_found else 1.0)


# ----------------------------------------------------------------------
# Which way up? A camera that looks at the page from the reader's side gives upside-down photos;
# it is the same for every page, so it is found once per camera and remembered
# ----------------------------------------------------------------------
TURNS = (0, 180, 90, 270)        # degrees clockwise; the most likely ones first


def turn_image(img, degrees: int):
    """The photo turned clockwise by degrees (0, 90, 180, 270)."""
    degrees = int(degrees) % 360
    return img if not degrees else img.rotate(-degrees, expand=True)


def turn_file(path: str, degrees: int) -> None:
    if int(degrees) % 360:
        from PIL import Image, ImageOps
        with Image.open(path) as img:
            turned = turn_image(ImageOps.exif_transpose(img).convert("RGB"), degrees)
        turned.save(path, "JPEG", quality=92)


def detect_turn(image, config, read=None) -> int | None:
    """How far photos must be turned (clockwise) to be upright: the turn with which OCR reads best.
    read(image) -> confidence 0..100 (default: Tesseract with the OCR settings of images). None when
    it cannot be decided (no Tesseract, or no turn reads well)."""
    from PIL import Image
    img = Image.open(image) if isinstance(image, (str, Path)) else image
    img = img.convert("L")
    w, h = img.size                                  # the middle of the picture, smaller: quick
    img = img.crop((w // 6, h // 6, w - w // 6, h - h // 6))
    img.thumbnail((1400, 1400))
    if read is None:
        from .ocr import TesseractEngine, image_config
        view = image_config(config)
        engine = TesseractEngine(view)
        exe = engine.exe()
        if not exe:
            return None
        if "auto" in (view["ocr"].get("languages") or ["auto"]):
            # "auto" would look for the script again for every turn (slow): find it once, then read
            # every turn with that script's language
            from .ocr.indic import SCRIPT_DEFAULT_LANG
            script = None
            for deg in (0, 180):
                script = engine._osd_script(exe, turn_image(img, deg))
                if script:
                    break
            lang = "eng" if script == "Latin" else SCRIPT_DEFAULT_LANG.get(script or "")
            if lang:
                view["ocr"]["languages"] = [lang]
                engine = TesseractEngine(view)

        def read(im):
            engine.recognize(im)
            return float(getattr(engine, "last_confidence", -1))
    scores = {}
    for deg in TURNS:
        scores[deg] = read(turn_image(img, deg))
        if len(scores) == 2 and max(scores.values()) >= 70 and abs(scores[0] - scores[180]) >= 20:
            break                                    # upright or upside down, clearly
    best = max(scores, key=scores.get)
    return best if scores[best] >= 45 else None


def scans_folder(config=None) -> Path:
    """Documents\\Sharada Reader\\Camera scans, or the folder chosen in Preferences."""
    chosen = (config["images"].get("camera_folder", "") if config is not None else "") or ""
    if chosen:
        return Path(chosen)
    docs = Path(os.environ.get("USERPROFILE") or Path.home()) / "Documents"
    return docs / "Sharada Reader" / "Camera scans"


def new_scan_name(now: datetime.datetime | None = None) -> str:
    now = now or datetime.datetime.now()
    return now.strftime("Camera scan %Y-%m-%d %H-%M-%S")


def save_pages(photos: list[str], target: str) -> str:
    """All photos as one multi-page TIFF (JPEG inside, so it stays small). Returns its path."""
    from PIL import Image, ImageOps
    if not photos:
        raise CameraError("No page was captured.")
    images = []
    try:
        for path in photos:
            with Image.open(path) as img:
                images.append(ImageOps.exif_transpose(img).convert("RGB"))
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        try:
            images[0].save(target, save_all=True, append_images=images[1:], compression="jpeg", quality=90)
        except (OSError, ValueError):          # Pillow without libtiff's JPEG: lossless instead
            images[0].save(target, save_all=True, append_images=images[1:], compression="tiff_deflate")
    finally:
        for img in images:
            img.close()
    return target
