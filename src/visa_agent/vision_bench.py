"""Vision benchmark: how well does each passport reader cope with real-world photos?

The plain eval uses clean synthetic pages. Customers send phone photos: tilted, blurred, with
glare from a lamp, in a dim room, JPEG-squashed by WhatsApp. This module makes those versions of
synthetic pages and runs every reader on the same set:

  ocr-page         OCR on the whole page, straightened (Apple's OCR on a Mac, else tesseract)
  ocr-strip        tesseract on the strip only: straightened, cut out, cleaned up and enlarged
  model:<name>     an open vision model through any OpenAI-compatible server (Ollama, LM Studio)
  pipeline         the product's real order: OCR first, then the model, then the code checks

Three outcomes per page, from the customer's side:
  correct  the reading passed the check digits and matches the truth
  refused  the code would not accept it, so the customer is asked for a better photo (safe)
  WRONG    the code accepted a reading that does not match the truth. This must stay at 0.

Every sample is fake and marked SAMPLE. Nothing here needs a real passport.
"""
from __future__ import annotations

import io
import os
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Iterator, Optional

from . import samples

CONDITIONS = ["clean", "blur", "tilt", "glare", "low_light", "phone"]
CONDITION_TEXT = {
    "clean": "flat scan",
    "blur": "out of focus",
    "tilt": "page turned 3 to 7 degrees",
    "glare": "lamp glare on the page",
    "low_light": "dim room, grainy",
    "phone": "phone photo: angle, blur, grain, WhatsApp-style JPEG",
}

SURNAMES = ["SHARMA", "VERMA", "IYER", "REDDY", "BANERJEE", "SINGH", "PATEL", "NAIR", "KHAN", "DAS",
            "MUKHERJEE", "CHOUDHARY", "GUPTA", "MENON", "RAO", "JOSHI"]
GIVEN = ["RAHUL KUMAR", "PRIYA", "ANANYA", "VIKRAM", "SNEHA RANI", "ARJUN", "MEERA", "ADITYA", "KAVYA",
         "ROHAN", "POOJA", "SURESH BABU", "NEHA", "KARAN", "DIVYA", "AMIT"]


@dataclass
class Page:
    number: str
    dob: date
    expiry: date
    surname: str
    line1: str
    line2: str
    clean_png: bytes


def make_pages(n: int, today: date, seed: int = 7) -> list[Page]:
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        num = rng.choice("ABCDEFGHJKLMNPRSTUVWZ") + "".join(rng.choice("0123456789") for _ in range(7))
        dob = date(rng.randint(1955, 2012), rng.randint(1, 12), rng.randint(1, 28))
        exp = today + timedelta(days=rng.randint(300, 3500))
        sur, giv = rng.choice(SURNAMES), rng.choice(GIVEN)
        l1, l2 = samples.mrz_lines(sur, giv, num, dob, exp, sex=rng.choice("MF"))
        out.append(Page(num, dob, exp, sur, l1, l2, samples.passport_png(l1, l2)))
    return out


# ---------- making photos worse, the way phones do ----------

def _noise(img, amount: float, rng: random.Random):
    from PIL import Image
    grain = Image.effect_noise(img.size, 40 * amount).convert("RGB")
    return Image.blend(img, grain, 0.18 * amount)


def _on_table(img, angle: float):
    """Rotate as if the page lies askew on a desk (grey-brown background shows at the corners)."""
    return img.rotate(angle, resample=3, expand=True, fillcolor=(118, 104, 92))


def degrade(png: bytes, condition: str, rng: random.Random) -> bytes:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
    img = Image.open(io.BytesIO(png)).convert("RGB")
    fmt, q = "PNG", None
    if condition == "blur":
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(1.8, 2.6)))
    elif condition == "tilt":
        img = _on_table(img, rng.choice([-1, 1]) * rng.uniform(3, 7))
    elif condition == "glare":
        w, h = img.size
        layer = Image.new("L", img.size, 0)
        cx, cy = rng.uniform(0.25, 0.75) * w, rng.uniform(0.55, 0.85) * h   # often over the strip
        rx, ry = rng.uniform(0.12, 0.2) * w, rng.uniform(0.1, 0.16) * h
        ImageDraw.Draw(layer).ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=215)
        layer = layer.filter(ImageFilter.GaussianBlur(min(rx, ry) / 2.5))
        img = Image.composite(Image.new("RGB", img.size, (255, 255, 250)), img, layer)
    elif condition == "low_light":
        img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.38, 0.5))
        img = ImageEnhance.Contrast(img).enhance(0.7)
        img = _noise(img, 1.0, rng)
    elif condition == "phone":
        w, h = img.size
        # perspective: one edge closer to the camera than the other
        d = rng.uniform(0.03, 0.06)
        quad = (w * d * rng.random(), h * d * rng.random(), w * d * rng.random(), h * (1 - d * rng.random()),
                w * (1 - d * rng.random()), h, w, 0)
        img = img.transform(img.size, Image.Transform.QUAD, quad, resample=3, fillcolor=(118, 104, 92))
        img = _on_table(img, rng.uniform(-2.5, 2.5))
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.8, 1.3)))
        img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.75, 0.95))
        img = _noise(img, 0.6, rng)
        img = img.resize((1000, int(1000 * img.height / img.width)))
        fmt, q = "JPEG", rng.randint(30, 45)
    elif condition != "clean":
        raise ValueError(f"unknown condition {condition}")
    buf = io.BytesIO()
    img.save(buf, fmt, **({"quality": q} if q else {}))
    return buf.getvalue()


# ---------- readers: image -> verified MRZ or a refusal ----------

@dataclass
class Reading:
    verified: bool
    number: Optional[str] = None
    dob: Optional[date] = None
    expiry: Optional[date] = None
    problems: list[str] = field(default_factory=list)


def _from_text(text: Optional[str], today: date) -> Reading:
    from .collection.mrz import MRZError
    from .collection.passport import find_mrz_lines, parse_with_repair
    found = find_mrz_lines(text or "")
    if not found:
        return Reading(False, problems=["strip not found"])
    try:
        m = parse_with_repair(found[0], found[1], today=today)
    except MRZError as e:
        return Reading(False, problems=[str(e)])
    if not m.valid:
        return Reading(False, problems=["check digits failed"])
    return Reading(True, m.passport_number, m.birth_date, m.expiry_date)


def tesseract_available() -> bool:
    try:
        import pytesseract  # type: ignore
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_engine() -> str:
    """The OCR the product uses here: Apple's Vision OCR on a Mac (ocrmac), else tesseract."""
    try:
        import ocrmac  # type: ignore  # noqa: F401
        return "apple-ocr"
    except Exception:
        return "tesseract" if tesseract_available() else ""


def read_ocr_page(img: bytes, today: date) -> Reading:
    from .collection.passport import ocr_image
    return _witnessed(_from_text(text := ocr_image(img), today), text)


def _witnessed(r: Reading, page_text: Optional[str]) -> Reading:
    """The product's second witness for the number's first letter (see printed_number_check)."""
    from .collection.passport import LOOKALIKE_TEN, printed_number_check
    if not r.verified:
        return r
    w = printed_number_check(r.number or "", page_text)
    if w == "differs" or (w == "unknown" and (r.number or "")[:1] in LOOKALIKE_TEN):
        return Reading(False, problems=[f"first letter of the number not confirmed ({w})"])
    return r


def read_product(img: bytes, today: date) -> Reading:
    """Exactly what the product does with an uploaded passport photo (OCR, strip, then the model if set)."""
    from .collection.passport import check_passport
    from .collection.checks import DocStatus
    r = check_passport(image=img, today=today)
    f = r.fields
    # Accepted = check digits pass and nothing is left for the customer to confirm.
    if r.status in (DocStatus.OK, DocStatus.WARN, DocStatus.PROBLEM) and f.get("check_digits_ok") and not f.get("confirm_number"):
        return Reading(True, f["passport_number"], date.fromisoformat(f["birth_date"]), date.fromisoformat(f["expiry_date"]))
    return Reading(False, problems=r.messages[:1])


def read_ocr_strip(img: bytes, today: date) -> Reading:
    from .collection.passport import ocr_strip
    return _from_text(ocr_strip(img), today)


def _from_model(out: dict, v: dict) -> Reading:
    from .collection.mrz import parse_td3
    if not v["verified"]:
        return Reading(False, problems=v["problems"])
    m = parse_td3(*v["mrz"])
    return Reading(True, m.passport_number, m.birth_date, m.expiry_date)


@contextmanager
def vision_model(name: str, url: Optional[str] = None) -> Iterator[None]:
    """Point the vision client at another model (and server) for a while."""
    keys = {"VISA_AGENT_VISION_MODEL": name, **({"VISA_AGENT_VISION_URL": url} if url else {})}
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def parse_model_spec(spec: str) -> tuple[str, str, Optional[str]]:
    """'label=model@url' -> (label, model, url). Label and @url are optional:
    'gemma3:4b' or 'tuned=mlx-community/gemma-3-4b-it-4bit@http://127.0.0.1:8091/v1'."""
    label, _, rest = spec.partition("=") if "=" in spec else ("", "", spec)
    model, _, url = rest.partition("@")
    return (label or model), model, (url or None)


def model_reader(name: str, url: Optional[str] = None) -> Callable[[bytes, date], Reading]:
    from .llm import vision

    def read(img: bytes, today: date) -> Reading:
        with vision_model(name, url):
            out, v = vision.read_passport(img, today=today)
        return _from_model(out, v)
    return read


def pipeline_reader(name: Optional[str], url: Optional[str] = None) -> Callable[[bytes, date], Reading]:
    """The product end to end, with this vision model (or none) behind the OCR."""
    def read(img: bytes, today: date) -> Reading:
        if not name:
            with _no_model():
                return read_product(img, today)
        with vision_model(name, url):
            return read_product(img, today)
    return read


@contextmanager
def _no_model() -> Iterator[None]:
    old = os.environ.pop("VISA_AGENT_VISION_MODEL", None)
    try:
        yield
    finally:
        if old is not None:
            os.environ["VISA_AGENT_VISION_MODEL"] = old


# ---------- running and scoring ----------

@dataclass
class Cell:
    correct: int = 0
    refused: int = 0
    wrong: int = 0
    seconds: float = 0.0
    examples: list[dict] = field(default_factory=list)

    @property
    def n(self) -> int:
        return self.correct + self.refused + self.wrong


def score(r: Reading, p: Page) -> str:
    if not r.verified:
        return "refused"
    same = r.number == p.number and r.dob == p.dob and r.expiry == p.expiry
    return "correct" if same else "wrong"


def run(readers: dict[str, Callable[[bytes, date], Reading]], *, n: int = 10, today: Optional[date] = None,
        conditions: Optional[list[str]] = None, seed: int = 7, progress: Callable[[str], None] = lambda s: None,
        save_images: Optional[str] = None) -> dict[str, dict[str, Cell]]:
    today = today or date.today()
    conditions = conditions or CONDITIONS
    pages = make_pages(n, today, seed)
    rng = random.Random(seed + 1)
    images = {c: [degrade(p.clean_png, c, rng) for p in pages] for c in conditions}
    if save_images:
        os.makedirs(save_images, exist_ok=True)
        for c in conditions:
            ext = "jpg" if c == "phone" else "png"
            with open(os.path.join(save_images, f"{c}-0.{ext}"), "wb") as f:
                f.write(images[c][0])
    results: dict[str, dict[str, Cell]] = {}
    for name, reader in readers.items():
        results[name] = {}
        for c in conditions:
            cell = Cell()
            t0 = time.perf_counter()
            for i, (p, img) in enumerate(zip(pages, images[c])):
                try:
                    r = reader(img, today)
                except Exception as e:  # noqa: BLE001 - a crash counts as a refusal, and is shown
                    r = Reading(False, problems=[f"error: {str(e)[:80]}"])
                outcome = score(r, p)
                setattr(cell, outcome, getattr(cell, outcome) + 1)
                if outcome == "wrong" or (outcome == "refused" and len(cell.examples) < 3):   # every wrong one is kept
                    cell.examples.append({"page": i, "outcome": outcome, "truth": p.number,
                                          "read": r.number, "problems": r.problems})
            cell.seconds = (time.perf_counter() - t0) / max(1, len(pages))
            results[name][c] = cell
            progress(f"{name:<22} {c:<10} correct {cell.correct}/{cell.n}  wrong {cell.wrong}  {cell.seconds:.1f}s/page")
    return results


def report(results: dict[str, dict[str, Cell]], n: int, note: str = "") -> str:
    conditions = next(iter(results.values())).keys() if results else []
    lines = ["# Vision benchmark: reading passports from real-world photos", ""]
    lines.append(f"{n} synthetic passport pages (fake people, marked SAMPLE), each in {len(conditions)} conditions. "
                 "A reading counts only if it passes all five check digits; the code refuses everything else "
                 "and asks for a better photo.")
    lines += ["", "**Correct readings** (out of %d). Wrong accepted readings are in brackets and must be 0." % n, ""]
    head = "| Reader | " + " | ".join(conditions) + " | Total | Wrong | Seconds/page |"
    lines += [head, "|" + "---|" * (len(conditions) + 4)]
    for name, row in results.items():
        cells, tot, wrong = [], 0, 0
        for c in conditions:
            x = row[c]
            tot += x.correct
            wrong += x.wrong
            cells.append(f"{x.correct}" + (f" **({x.wrong})**" if x.wrong else ""))
        secs = sum(x.seconds for x in row.values()) / max(1, len(row))
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {tot}/{n * len(conditions)} | {wrong} | {secs:.1f} |")
    lines += ["", "Conditions:", ""] + [f"- **{c}**: {CONDITION_TEXT[c]}" for c in conditions]
    if note:
        lines += ["", note]
    lines += ["", "Run it: `visa-agent vision-bench --models gemma3:4b` (see README, Vision)."]
    return "\n".join(lines) + "\n"


def to_json(results: dict[str, dict[str, Cell]]) -> dict:
    return {name: {c: {"correct": x.correct, "refused": x.refused, "wrong": x.wrong,
                       "seconds_per_page": round(x.seconds, 2), "examples": x.examples}
                   for c, x in row.items()} for name, row in results.items()}
