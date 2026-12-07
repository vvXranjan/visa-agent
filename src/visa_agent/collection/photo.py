"""Visa photo checks: shape, resolution and a plain light background.

Face position, glasses and expression still need a human check (or a face
model later); we say so instead of pretending.
"""
from __future__ import annotations

import io
from statistics import mean, pstdev

from PIL import Image, ImageOps, UnidentifiedImageError

from .checks import CheckResult, DocStatus

SPECS = {
    # width_mm, height_mm
    "SCHENGEN": (35, 45),
    "GB": (35, 45),
    "US": (51, 51),
    "default": (35, 45),
}
MIN_DPI = 300            # print quality for a 35 x 45 mm photo: about 413 x 531 px
RATIO_TOLERANCE = 0.04   # 4 %


def check_photo(data: bytes, destination: str = "default") -> CheckResult:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError):
        return CheckResult(status=DocStatus.PROBLEM, messages=["This file is not an image we can open. Send a JPG or PNG photo."])

    w_mm, h_mm = SPECS.get(destination, SPECS["default"])
    w, h = img.size
    msgs: list[str] = []
    status = DocStatus.OK

    want = w_mm / h_mm
    ratio = w / h
    if abs(ratio - want) / want > RATIO_TOLERANCE:
        status = DocStatus.PROBLEM
        msgs.append(f"The photo shape is wrong. It must be {w_mm} x {h_mm} mm (portrait). We can crop it for you if the face is centred.")

    min_w = round(w_mm / 25.4 * MIN_DPI)
    min_h = round(h_mm / 25.4 * MIN_DPI)
    if w < min_w or h < min_h:
        status = DocStatus.PROBLEM
        msgs.append(f"The photo is too small ({w} x {h} px). It needs at least {min_w} x {min_h} px. Take it again closer, in good light.")

    # Background: sample a strip along the top and both sides (not the bottom: shoulders).
    gray = img.convert("L")
    strip = max(2, int(min(w, h) * 0.06))
    px = []
    for region in [(0, 0, w, strip), (0, 0, strip, h // 2), (w - strip, 0, w, h // 2)]:
        px.extend(gray.crop(region).resize((20, 20)).tobytes())
    bright, spread = mean(px), pstdev(px)
    if bright < 185:
        status = DocStatus.PROBLEM if status == DocStatus.PROBLEM else DocStatus.WARN
        msgs.append("The background looks dark. Use a plain white or light grey wall.")
    elif spread > 28:
        status = DocStatus.PROBLEM if status == DocStatus.PROBLEM else DocStatus.WARN
        msgs.append("The background is not plain. Stand in front of a plain light wall with no shadows.")

    if status == DocStatus.OK:
        msgs.append("Photo size and background look right. Our expert will check the face position.")
    return CheckResult(status=status, messages=msgs,
                       fields={"width_px": w, "height_px": h, "background_brightness": round(bright),
                               "background_spread": round(spread, 1)})
