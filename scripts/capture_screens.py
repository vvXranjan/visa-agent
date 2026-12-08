"""Screenshots and the demo GIF for the README, taken from the running app in demo mode.

    uvicorn visa_agent.api:app --port 8000 &
    python scripts/capture_screens.py http://127.0.0.1:8000 --token "$VISA_AGENT_EXPERT_TOKEN"

Writes docs/img/*.png and docs/img/demo.gif. Everything shown is sample data.
"""
from __future__ import annotations

import argparse
import io
import sys
from datetime import date, timedelta
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

OUT = Path("docs/img")
FRAMES: list[tuple[bytes, int]] = []   # (png, milliseconds on screen)


def frame(page, ms: int = 1400) -> None:
    FRAMES.append((page.screenshot(), ms))


def save(page, name: str, full: bool = False) -> None:
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)


def trip(page, country: str, gif: bool) -> None:
    page.wait_for_selector("#cq")
    while page.locator("[data-rm]").count():
        page.click("[data-rm] >> nth=0")
    page.type("#cq", country, delay=40)
    page.wait_for_selector("#sug [data-code]")
    gif and frame(page, 900)
    page.click("#sug [data-code]")
    page.click("#next")
    dep = date.today() + timedelta(days=50)
    page.fill("#dDep", dep.isoformat())
    page.fill("#dRet", (dep + timedelta(days=6)).isoformat())
    gif and frame(page, 900)
    page.click("#next")
    page.click('[data-pick="purpose"] >> nth=0')
    page.click("#next")
    page.click('[data-pick="job"] >> nth=0')
    page.click("#next")
    # Age and passport expiry: keep the demo's answers, which match its sample passport.
    if not page.input_value("#ageIn"):
        page.fill("#ageIn", "34")
    page.click("#next")
    if not page.input_value("#pExp"):
        page.fill("#pExp", (date.today() + timedelta(days=365 * 6)).isoformat())
    page.click("#next")
    if page.locator("#heldNo").count():
        page.click("#heldNo")
    else:
        page.click('[data-pick="schengen"][data-v="0"]')
    page.click("#next")
    page.click('[data-pick="refusal"][data-v="no"]')
    page.wait_for_selector(".review")
    page.wait_for_timeout(300)
    gif and frame(page, 2200)
    gif and page.screenshot(path=str(OUT / "review.png"))
    page.click("#next")
    page.wait_for_selector("#startDocs", timeout=30000)
    page.wait_for_timeout(600)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--token", required=True)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        desk = b.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
        page = desk.new_page()
        page.goto(a.base + "/", wait_until="networkidle")
        save(page, "home")
        frame(page, 1800)

        page.goto(a.base + "/app?demo=1", wait_until="networkidle")
        trip(page, "France", gif=True)
        save(page, "plan")
        frame(page, 2600)
        page.mouse.wheel(0, 520)
        page.wait_for_timeout(400)
        frame(page, 2200)

        page.click("#startDocs")
        page.wait_for_selector("[data-primary]")
        page.click("[data-primary]")
        page.wait_for_selector("#fillAll")
        frame(page, 1200)
        page.click("#fillAll")
        page.wait_for_function("() => !document.querySelector('#fillAll') && !document.querySelector('.spin')",
                               timeout=120000)
        page.wait_for_timeout(7000)        # let the toasts fade
        save(page, "documents")
        frame(page, 2600)

        page.locator("[data-open-chat]:visible").first.click()
        page.fill("#say", "Do I need travel insurance?")
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelectorAll('#log .bot').length >= 2", timeout=20000)
        page.wait_for_timeout(500)
        save(page, "assistant")
        frame(page, 2400)
        desk.close()

        ex = b.new_context(viewport={"width": 1280, "height": 800})
        page = ex.new_page()
        page.goto(a.base + "/expert", wait_until="networkidle")
        page.fill("#code", a.token)
        page.keyboard.press("Enter")
        page.wait_for_selector("#desk:not([hidden])")
        page.fill("#expertName", "A. Expert")
        page.wait_for_timeout(600)
        page.locator("#list [data-id], #list button").first.click()
        page.wait_for_timeout(1200)
        save(page, "expert")
        frame(page, 2600)
        ex.close()

        phone = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True,
                              has_touch=True)
        page = phone.new_page()
        page.goto(a.base + "/app?demo=1", wait_until="networkidle")
        trip(page, "United Arab Emirates", gif=False)
        save(page, "phone-plan")
        b.close()

    # A phone screenshot is 780 px wide: shrink to the README's width.
    ph = Image.open(OUT / "phone-plan.png")
    ph.resize((390, int(390 * ph.height / ph.width))).save(OUT / "phone-plan.png", optimize=True)

    imgs = [Image.open(io.BytesIO(png)).convert("RGB").resize((960, 600), Image.Resampling.LANCZOS) for png, _ in FRAMES]
    pal = [im.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for im in imgs]
    pal[0].save(OUT / "demo.gif", save_all=True, append_images=pal[1:], duration=[ms for _, ms in FRAMES],
                loop=0, optimize=True, disposal=1)
    for f in sorted(OUT.iterdir()):
        print(f"{f}  {f.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
