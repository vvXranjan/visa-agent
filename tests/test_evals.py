"""The evaluation suites double as a regression gate: safety suites must stay at 100%."""
from datetime import date
from pathlib import Path

from visa_agent import evals

ROOT = Path(__file__).resolve().parents[1]
T = date(2026, 12, 7)


def test_safety_suites_are_perfect(brain, monkeypatch):
    # The vision suite must not call a real model from the test run, even if the shell has one set up.
    monkeypatch.delenv("VISA_AGENT_VISION_URL", raising=False)
    monkeypatch.delenv("VISA_AGENT_VISION_MODEL", raising=False)
    suites = {s.name: s for s in evals.run_all(brain, ROOT, today=T)}
    for name in ("discovery", "documents", "language"):
        s = suites[name]
        failed = [(c, d) for c, ok, d in s.checks if not ok]
        assert not failed, (name, failed)
    assert suites["vision"].total == 0 and "Skipped" in suites["vision"].note


def test_vision_suite_scores_a_reader():
    calls = []

    def reader(img):
        calls.append(img)
        return {"is_passport": True}            # reads nothing useful: every check must fail, nothing crashes
    s = evals.run_vision(T, n=3, reader=reader)
    assert s.total == 6 and s.passed == 0 and len(calls) == 3


def test_report_renders():
    s = evals.Suite("x")
    s.add("a", True)
    s.add("b", False, "why")
    text = evals.report([s])
    assert "| x | 1/2 | 50.0% |" in text and "**b**: why" in text
