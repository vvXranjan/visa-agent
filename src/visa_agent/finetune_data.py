"""Training data for fine-tuning a small vision model to read passport strips (R3).

Each example is one synthetic passport photo (fake person, marked SAMPLE) made worse the way phones
do (blur, tilt, glare, dim light, JPEG), with the exact prompt the product sends and the exact JSON
answer it should give. The format is what `python -m mlx_vlm.train` reads: one folder with
train.jsonl and valid.jsonl, each row {"images": [path], "messages": [system, user, assistant]}.

Three kinds of example, as the product uses them:
  - the whole page with the "passport" prompt (printed fields + both strip lines)
  - the strip alone, enlarged, with the "strip" prompt (the product's second, zoomed pass)
  - a few pictures that are NOT passports, answered with is_passport false and nulls, so the
    model learns to say "not a passport" instead of inventing a strip

Seeds start at 100000, far from the benchmark's (7 and 11): the "after" score is measured on pages
the model never saw. Issue date and place are not printed on the sample page, so the target answer
for them is null: the model is taught to write null rather than guess.
"""
from __future__ import annotations

import io
import json
import random
from datetime import date
from pathlib import Path
from typing import Optional

from . import samples, vision_bench
from .llm.vision import PROMPTS, SYSTEM, strip_crop

SEED_BASE = 100_000
CONDITION_WEIGHTS = {"clean": 1, "blur": 2, "tilt": 2, "glare": 2, "low_light": 2, "phone": 3}


def _target_passport(p: vision_bench.Page, sex: str) -> dict:
    from .collection.mrz import parse_td3
    m = parse_td3(p.line1, p.line2)
    return {
        "sex": sex, "is_passport": True,
        "mrz_line1": p.line1.rstrip("<"), "mrz_line2": p.line2,
        "surname": m.surname, "given_names": m.given_names, "passport_number": m.passport_number,
        "date_of_birth": m.birth_date.isoformat(), "date_of_expiry": m.expiry_date.isoformat(),
        "date_of_issue": None, "place_of_issue": None,
    }


def _not_passport(rng: random.Random) -> bytes:
    """A passport-sized photo, or a page of text: things customers upload by mistake."""
    if rng.random() < 0.5:
        return samples.photo_png()
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (1400, 980), (250, 250, 247))
    d = ImageDraw.Draw(img)
    font = samples._font(28)
    lines = ["STATE BANK OF INDIA - ACCOUNT STATEMENT (SAMPLE)", "Account holder: RAHUL KUMAR SHARMA",
             "Date        Narration                    Debit      Credit     Balance"]
    for _ in range(14):
        lines.append(f"{rng.randint(1, 28):02d}/0{rng.randint(1, 9)}/2026  UPI/{rng.randint(10**8, 10**9)}"
                     f"        {rng.randint(100, 9000):>7}.00              {rng.randint(10**4, 10**6):>9}.00")
    for i, t in enumerate(lines):
        d.text((50, 50 + i * 56), t, font=font, fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _row(image_path: Path, kind: str, answer: dict) -> dict:
    return {"images": [str(image_path.resolve())],
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": PROMPTS[kind]},
                         {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]}


def build(out: Path, n_train: int = 800, n_valid: int = 80, today: Optional[date] = None,
          not_passport_share: float = 0.05, strip_share: float = 0.4) -> dict:
    """Write out/images/*, out/train.jsonl and out/valid.jsonl. Returns counts."""
    today = today or date.today()
    out.mkdir(parents=True, exist_ok=True)
    (out / "images").mkdir(exist_ok=True)
    conds = [c for c, w in CONDITION_WEIGHTS.items() for _ in range(w)]
    counts = {}
    for split, n, seed in (("train", n_train, SEED_BASE), ("valid", n_valid, SEED_BASE + 50_000)):
        rng = random.Random(seed)
        pages = vision_bench.make_pages(n, today, seed=seed)
        rows = []
        for i, p in enumerate(pages):
            name = f"{split}-{i:05d}"
            if rng.random() < not_passport_share:
                path = out / "images" / f"{name}-other.png"
                path.write_bytes(_not_passport(rng))
                rows.append(_row(path, "passport", {"is_passport": False, "sex": None, "mrz_line1": None,
                                                     "mrz_line2": None, "surname": None, "given_names": None,
                                                     "passport_number": None, "date_of_birth": None,
                                                     "date_of_expiry": None, "date_of_issue": None,
                                                     "place_of_issue": None}))
                continue
            cond = rng.choice(conds)
            img = vision_bench.degrade(p.clean_png, cond, rng)
            sex = p.line2[20]
            if rng.random() < strip_share:
                crop = strip_crop(img)
                if crop is None:
                    continue
                path = out / "images" / f"{name}-strip-{cond}.png"
                path.write_bytes(crop)
                rows.append(_row(path, "strip", {"mrz_line1": p.line1.rstrip("<"), "mrz_line2": p.line2}))
            else:
                path = out / "images" / f"{name}-page-{cond}.{'jpg' if cond == 'phone' else 'png'}"
                path.write_bytes(img)
                rows.append(_row(path, "passport", _target_passport(p, sex)))
        with (out / f"{split}.jsonl").open("w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        counts[split] = len(rows)
    return counts
