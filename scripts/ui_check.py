"""Click through the whole site like a customer and an expert, and report anything broken.

Run a server first, then:
    python scripts/ui_check.py http://127.0.0.1:8000 --token <expert access code>

It checks every page on desktop and phone sizes, walks a Schengen demo trip and a Dubai trip from
the wizard to filled documents, opens the case on the expert desk, and fails on any browser error,
failed request, page wider than the screen, or accessibility problem that axe reports as serious.
Screenshots go to ui-check/.
"""

from __future__ import annotations

import argparse
import json
import sys
import re
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

AXE_URL = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"
OUT = Path("ui-check")
PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1366, "height": 900}


class Report:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.passed: list[str] = []

    def ok(self, what: str) -> None:
        self.passed.append(what)
        print("  ok   ", what)

    def bad(self, what: str) -> None:
        self.problems.append(what)
        print("  FAIL ", what)

    def check(self, cond: bool, what: str) -> None:
        self.ok(what) if cond else self.bad(what)


def watch(page: Page, rep: Report, label: str) -> None:
    """Every console error, uncaught exception and failed request counts as a problem."""
    page.on("pageerror", lambda e: rep.bad(f"{label}: script error: {e}"))
    # "Failed to load resource" repeats a failed response, which the handler below already judges.
    page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text
            and rep.bad(f"{label}: console error: {m.text[:200]}"))

    def response(r):
        # 4xx answers the page asked for on purpose (a wrong access code) are tested separately.
        if r.status >= 500 or (r.status >= 400 and "/expert/login" not in r.url):
            rep.bad(f"{label}: {r.status} {r.request.method} {r.url}")

    page.on("response", response)


def fits(page: Page, rep: Report, label: str) -> None:
    wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    rep.check(wide <= 1, f"{label}: nothing wider than the screen ({wide}px extra)")


def axe(page: Page, rep: Report, label: str, axe_src: str | None) -> None:
    if not axe_src:
        return
    page.add_script_tag(content=axe_src)
    res = page.evaluate("async () => (await axe.run(document, {resultTypes: ['violations']})).violations"
                        ".filter(v => v.impact === 'serious' || v.impact === 'critical')"
                        ".map(v => v.id + ': ' + v.nodes.length + ' (' + v.nodes[0].target.join(' ') + ')')")
    rep.check(not res, f"{label}: no serious accessibility problems" + (f" {res}" if res else ""))


def shot(page: Page, name: str) -> None:
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)


def walk_wizard(page: Page, rep: Report, label: str, country: str, uae: bool) -> None:
    page.wait_for_selector("#cq")
    while page.locator("[data-rm]").count():  # the demo starts with a sample trip
        page.click("[data-rm] >> nth=0")
    page.fill("#cq", country)
    page.wait_for_selector("#sug [data-code]")
    page.click("#sug [data-code]")
    rep.check(page.locator("[data-rm]").count() == 1, f"{label}: {country} added")
    page.click("#next")
    dep = date.today() + timedelta(days=50)
    page.fill("#dDep", dep.isoformat())
    page.fill("#dRet", (dep + timedelta(days=6)).isoformat())
    page.click("#next")
    page.click('[data-pick="purpose"] >> nth=0')
    page.click("#next")
    page.click('[data-pick="job"] >> nth=0')
    page.click("#next")
    page.fill("#ageIn", "31")
    page.click("#next")
    page.fill("#pExp", (date.today() + timedelta(days=365 * 6)).isoformat())
    page.click("#next")
    if uae:
        page.click("#heldNo")
        page.click("#next")
    else:
        page.click('[data-pick="schengen"][data-v="0"]')
        page.click("#next")
    page.click('[data-pick="refusal"][data-v="no"]')
    # The last answer leads to the review page, not straight to the check.
    page.wait_for_selector(".review", timeout=5000)
    rep.check(page.url.endswith("#trip/review"), f"{label}: review page has its own address")
    text = page.locator(".review").inner_text()
    rep.check("Not answered" not in text and "nights" in text and "Ever refused a visa" in text, f"{label}: review shows every answer")
    # Edit from the review page, then come straight back to it.
    page.click("[data-edit='why']")
    page.wait_for_selector("[data-pick='purpose']")
    rep.check(page.url.endswith("#trip/why") and "back to review" in page.inner_text("#next").lower(),
              f"{label}: Edit opens that page and offers to go back to review")
    page.click('[data-pick="purpose"] >> nth=1')
    page.wait_for_selector(".review", timeout=5000)
    rep.check("Business" in page.locator(".review").inner_text(), f"{label}: the edited answer shows on review")
    page.click("[data-edit='why']")
    page.click('[data-pick="purpose"] >> nth=0')
    page.wait_for_selector(".review", timeout=5000)
    # Browser Back goes to the previous page of the wizard, not out of the app.
    page.go_back()
    page.wait_for_timeout(300)
    rep.check("/app" in page.url and "#trip/" in page.url, f"{label}: browser Back stays in the wizard")
    page.go_forward()
    page.wait_for_selector(".review", timeout=5000)
    page.locator("#next").scroll_into_view_if_needed()
    covered = page.evaluate("""() => { const b = document.querySelector('#next').getBoundingClientRect();
        const el = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
        return !(el && el.closest('#next')); }""")
    rep.check(not covered, f"{label}: Check my visa button is not hidden under anything")
    rep.check(page.inner_text("#next").strip() == "Check my visa", f"{label}: Check my visa is on the review page")
    shot(page, f"{label}-wizard-last")
    page.click("#next")
    page.wait_for_selector("#startDocs, .verdict, .stamp", timeout=30000)
    rep.ok(f"{label}: plan shown after Check my visa")
    rep.check("(6)" in page.locator("#view").inner_text(), f"{label}: nights follow the dates (6)")
    # A page-wide class once turned every visa card's header into a dark bar on phones.
    bad = page.evaluate("""() => [...document.querySelectorAll('.visa .top')].filter((e) => {
        const st = getComputedStyle(e); return st.position === 'sticky' || st.backgroundColor !== 'rgba(0, 0, 0, 0)'; }).length""")
    rep.check(bad == 0, f"{label}: visa card headers look like cards, not the page header")
    shot(page, f"{label}-plan")


def trip_length(page: Page, rep: Report) -> None:
    """A month in Germany (typed, not 23 taps), spreading nights over stops, and the 90-day note."""
    page.wait_for_selector("#cq")
    while page.locator("[data-rm]").count():
        page.click("[data-rm] >> nth=0")
    page.fill("#cq", "Germany")
    page.click("#sug [data-code]")
    page.fill("[data-ni='0']", "30")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    rep.check(page.input_value("[data-ni='0']") == "30", "month: nights can be typed (30)")
    page.fill("[data-ni='0']", "100")
    page.keyboard.press("Enter")
    rep.check(page.locator(".long-note").count() == 1, "month: over 90 Schengen nights shows the long-stay note")
    page.fill("[data-ni='0']", "30")
    page.keyboard.press("Enter")
    rep.check(page.locator(".long-note").count() == 0, "month: note goes away at 30 nights")
    page.fill("#cq", "Italy")
    page.click("#sug [data-code]")
    page.click("#next")
    dep = date.today() + timedelta(days=60)
    page.fill("#dDep", dep.isoformat())
    page.fill("#dRet", (dep + timedelta(days=40)).isoformat())
    page.wait_for_timeout(200)
    rep.check(page.locator("#fitStops").count() == 1, "month: dates that don't match the stops offer a one-click fix")
    page.click("#fitStops")
    page.wait_for_timeout(200)
    rep.check("Matches your stops" in page.locator(".trip-len").inner_text(), "month: after the fix the nights match the dates")


def flow(page: Page, rep: Report, base: str) -> None:
    """Page after page: own address per page, saved answers, no skipping ahead."""
    page.goto(base + "/app#trip/review", wait_until="networkidle")
    page.wait_for_selector("#cq")
    rep.check(page.url.endswith("#trip/where"), "flow: can't open the review page before answering")
    page.fill("#cq", "Japan")
    page.click("#sug [data-code]")
    page.click("#next")
    page.wait_for_selector("#dDep")
    rep.check(page.url.endswith("#trip/when"), "flow: each page has its own address")
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#dDep")
    rep.check(page.url.endswith("#trip/when"), "flow: a refresh stays on the same page")
    page.go_back()
    page.wait_for_selector("#cq")
    rep.check("Japan" in page.locator(".stops").inner_text(), "flow: answers are kept after a refresh")
    rep.check(page.locator(".stages [aria-current='step']").inner_text().strip().endswith("Your trip"),
              "flow: the stage bar shows where you are")


def documents(page: Page, rep: Report, label: str) -> None:
    page.click("#startDocs")
    page.wait_for_selector("[data-primary]", timeout=15000)
    page.click("[data-primary]")
    page.wait_for_selector("#fillAll", timeout=20000)
    page.click("#fillAll")
    # Every sample goes through the real checks; wait until nothing is left to upload.
    page.wait_for_function("() => !document.querySelector('#fillAll') && !document.querySelector('.spin')",
                           timeout=120000)
    page.wait_for_timeout(500)
    left = page.locator("[data-sample]").count()
    rep.check(left == 0, f"{label}: every document filled from samples ({left} left)")
    shot(page, f"{label}-docs")
    for tab in ("appt", "status", "trip"):
        page.click(f'#sideTabs [data-tab="{tab}"]') if page.is_visible("#sideTabs") else page.click(f'#barTabs [data-tab="{tab}"]')
        page.wait_for_timeout(300)
        rep.check(page.locator("#view").inner_text().strip() != "", f"{label}: {tab} page has content")
        shot(page, f"{label}-{tab}")


def where_is_my_visa(page: Page, rep: Report, label: str) -> None:
    """Status page: where it is, what is holding it up, when, official tracking, pasted update."""
    page.click('#sideTabs [data-tab="status"]') if page.is_visible("#sideTabs") else page.click('#barTabs [data-tab="status"]')
    page.wait_for_selector(".where h2")
    rep.check(page.locator(".where h2").inner_text().strip() != "", f"{label}: status says where the visa is")
    rep.check(page.locator(".eta .when").count() == 1, f"{label}: status shows the expected decision date")
    rep.check(page.locator(".obstacles li, .clear").count() >= 1, f"{label}: status says what is holding it up")
    links = page.locator("#trackCard a[target=_blank]")
    hrefs = [links.nth(i).get_attribute("href") for i in range(links.count())]
    rep.check(bool(hrefs) and all(h.startswith("https://") for h in hrefs), f"{label}: official tracking page linked ({hrefs[:1]})")
    page.fill("#trackText", "Your application is under process at the Embassy. Reference No: TEST12345678")
    page.click("#trackRead")
    page.wait_for_function("() => [...document.querySelectorAll('.history li')].some((l) => /reported by you/.test(l.textContent))", timeout=10000)
    rep.ok(f"{label}: a pasted update is read and shown as reported by you")
    rep.check("TEST12345678" in page.locator("#trackCard").inner_text(), f"{label}: the reference from the message is kept")
    shot(page, f"{label}-where")


def assistant(page: Page, rep: Report, label: str) -> None:
    fab = page.locator("[data-open-chat]:visible").first
    if not fab.count():
        rep.bad(f"{label}: no button opens the assistant")
        return
    fab.click()
    page.wait_for_selector("#say", state="visible")
    page.fill("#say", "How much is the visa fee?")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelectorAll('#log .bot').length >= 1", timeout=20000)
    rep.ok(f"{label}: assistant answers")
    page.keyboard.press("Escape")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--token", default="")
    ap.add_argument("--no-axe", action="store_true")
    ap.add_argument("--axe-file", help="a local axe.min.js (npm i axe-core) when the CDN is blocked")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    rep = Report()
    axe_src = None
    if a.axe_file:
        axe_src = Path(a.axe_file).read_text()
    elif not a.no_axe:
        try:
            axe_src = urllib.request.urlopen(AXE_URL, timeout=20).read().decode()
        except Exception as e:  # noqa: BLE001
            print("axe not downloaded, skipping accessibility checks:", e)

    with sync_playwright() as p:
        b = p.chromium.launch()
        for size_name, size in (("desktop", DESKTOP), ("phone", PHONE)):
            print(f"\n[{size_name}] static pages")
            ctx = b.new_context(viewport=size)
            page = ctx.new_page()
            watch(page, rep, size_name)
            for path in ("/", "/app", "/classic", "/expert"):
                page.goto(a.base + path, wait_until="networkidle")
                fits(page, rep, f"{size_name} {path}")
                axe(page, rep, f"{size_name} {path}", axe_src)
                shot(page, f"{size_name}{path.replace('/', '-') or '-home'}")
            page.goto(a.base + "/", wait_until="networkidle")
            rep.check(page.locator("#demoLink").count() == 1, f"{size_name}: demo link on home page")
            ctx.close()

        trips = [("schengen", "France", False, DESKTOP), ("dubai", "United Arab Emirates", True, PHONE)]
        for label, country, uae, size in trips:
            print(f"\n[{label}] demo trip")
            ctx = b.new_context(viewport=size)
            page = ctx.new_page()
            watch(page, rep, label)
            page.goto(a.base + "/app?demo=1", wait_until="networkidle")
            rep.check(page.is_visible("#demoBar"), f"{label}: demo banner shown")
            try:
                walk_wizard(page, rep, label, country, uae)
                fits(page, rep, f"{label} plan")
                axe(page, rep, f"{label} plan", axe_src)
                documents(page, rep, label)
                fits(page, rep, f"{label} documents")
                where_is_my_visa(page, rep, label)
                fits(page, rep, f"{label} status")
                axe(page, rep, f"{label} status", axe_src)
                assistant(page, rep, label)
                page.locator("[data-open-chat]:visible").first.click()
                page.click("#langBtn")
                page.wait_for_timeout(1500)
                rep.check(page.locator("#langBtn").inner_text().strip() == "English", f"{label}: Hindi switch works")
                page.click("#langBtn")
                page.wait_for_timeout(800)
                page.reload(wait_until="networkidle")
                rep.check(page.locator("#view").inner_text().strip() != "", f"{label}: trip comes back after reload")
            except Exception as e:  # noqa: BLE001
                rep.bad(f"{label}: stopped: {str(e).splitlines()[0]}")
                shot(page, f"{label}-stopped")
            ctx.close()

        print("\n[flow] page after page")
        ctx = b.new_context(viewport=DESKTOP)
        page = ctx.new_page()
        watch(page, rep, "flow")
        try:
            flow(page, rep, a.base)
        except Exception as e:  # noqa: BLE001
            rep.bad(f"flow: stopped: {str(e).splitlines()[0]}")
            shot(page, "flow-stopped")
        ctx.close()

        print("\n[month] trip length")
        ctx = b.new_context(viewport=PHONE)
        page = ctx.new_page()
        watch(page, rep, "month")
        page.goto(a.base + "/app?demo=1", wait_until="networkidle")
        try:
            trip_length(page, rep)
        except Exception as e:  # noqa: BLE001
            rep.bad(f"month: stopped: {str(e).splitlines()[0]}")
            shot(page, "month-stopped")
        shot(page, "month")
        ctx.close()

        print("\n[ids] session ids")
        ctx = b.new_context(viewport=DESKTOP)
        page = ctx.new_page()
        watch(page, rep, "ids")
        try:
            # A visitor from an older version has a short id saved; the server no longer accepts it.
            page.goto(a.base + "/app", wait_until="networkidle")
            page.evaluate("() => { localStorage.clear(); localStorage.setItem('va_user', 'web-abc123') }")
            page.reload(wait_until="networkidle")
            uid = page.evaluate("() => localStorage.getItem('va_user')")
            rep.check(bool(re.fullmatch(r"web-[0-9a-f]{24}", uid or "")), f"ids: an old short id is replaced ({uid})")
            rep.check(page.locator("#view").inner_text().strip() != "", "ids: the page still works after the swap")
            other = b.new_context(viewport=DESKTOP).new_page()
            other.goto(a.base + "/app", wait_until="networkidle")
            rep.check(other.evaluate("() => localStorage.getItem('va_user')") != uid, "ids: each visitor gets their own id")
            other.context.close()
        except Exception as e:  # noqa: BLE001
            rep.bad(f"ids: stopped: {str(e).splitlines()[0]}")
        ctx.close()

        if a.token:
            print("\n[expert] desk")
            ctx = b.new_context(viewport=DESKTOP)
            page = ctx.new_page()
            watch(page, rep, "expert")
            page.goto(a.base + "/expert", wait_until="networkidle")
            page.fill("#code", "wrong-code")
            page.keyboard.press("Enter")
            page.wait_for_timeout(600)
            rep.check(page.locator("#loginErr").inner_text().strip() != "", "expert: wrong code is refused")
            page.fill("#code", a.token)
            page.keyboard.press("Enter")
            page.wait_for_selector("#desk:not([hidden])", timeout=10000)
            page.fill("#expertName", "UI Check")
            page.wait_for_timeout(800)
            cases = page.locator("#list [data-id], #list button, #list .case")
            rep.check(cases.count() >= 1, f"expert: demo cases listed ({cases.count()})")
            if cases.count():
                cases.first.click()
                page.wait_for_timeout(1200)
                rep.check("Pick a case" not in page.locator("#main").inner_text(), "expert: case opens")
                shot(page, "expert-case")
                axe(page, rep, "expert case", axe_src)
            tabs = page.locator("#tabs button")
            for i in range(tabs.count()):
                tabs.nth(i).click()
                page.wait_for_timeout(500)
            rep.ok(f"expert: {tabs.count()} tabs open without errors")
            shot(page, "expert-last-tab")
            ctx.close()
        b.close()

    print(f"\n{len(rep.passed)} passed, {len(rep.problems)} failed. Screenshots in {OUT}/")
    (OUT / "result.json").write_text(json.dumps({"passed": rep.passed, "failed": rep.problems}, indent=2))
    return 1 if rep.problems else 0


if __name__ == "__main__":
    sys.exit(main())
