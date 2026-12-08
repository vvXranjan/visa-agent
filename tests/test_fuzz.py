"""Robustness: whatever a customer types or uploads, nothing crashes.

Property tests (Hypothesis) throw thousands of random inputs at the parsers, the
MRZ reader, the document checks and the whole conversation.
"""
import string
from datetime import date

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from visa_agent.collection.mrz import MRZError, parse_td3
from visa_agent.conversation import parsers as P
from visa_agent.conversation.flow import STEPS

T = date(2026, 12, 7)
SETTINGS = settings(max_examples=int(__import__("os").environ.get("FUZZ_EXAMPLES", "300")), deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])

# Text a person might really send: words, digits, dates, Hindi, emoji, punctuation, very long strings.
human = st.text(alphabet=st.sampled_from(list(string.printable) + list("अआइईउऊएऐओऔकखगघचछजझटठडढतथदधनपफबभमयरलवशसह्ािीुूेैोौं") + ["😀", "\u2708", "₹", "​"]),
                max_size=400)


@SETTINGS
@given(human)
def test_parsers_never_crash(text):
    P.find_country(text)
    P.parse_stops(text)
    P.parse_stop_items(text)
    P.parse_dates(text, T)
    P.parse_yes_no(text)
    P.parse_int(text)
    P.detect_hindi(text)
    P.parse_choice(text, [("a", ["alpha"]), ("b", ["beta"])])


@SETTINGS
@given(st.text(max_size=60), st.text(max_size=60))
def test_mrz_rejects_garbage_cleanly(l1, l2):
    try:
        parse_td3(l1, l2, today=T)
    except MRZError:
        pass                      # the only error a bad strip may raise


@SETTINGS
@given(st.lists(human, min_size=1, max_size=12))
def test_conversation_survives_any_sequence(chat_factory, messages):
    chat = chat_factory()
    for m in ["NEW"] + messages:
        replies = chat.handle("fuzz", m, today=T)
        assert isinstance(replies, list) and all(isinstance(r, str) for r in replies)
        assert chat.store.get("fuzz").step in {x.key for x in STEPS} | {"new", "done", "consent", "collecting"}


@SETTINGS
@given(st.binary(max_size=4096), st.sampled_from(["x.pdf", "x.png", "x.jpg", "x", "x.heic", "../../etc/passwd"]),
       st.sampled_from([None, "passport", "photo", "bank_statement", "nope", "../x"]))
def test_any_upload_is_answered_not_crashed(chat_factory, data, name, doc_id):
    chat = chat_factory()
    for m in ["NEW", "France 5", "10 May 2027 to 15 May 2027", "1", "1", "30", "10 Mar 2019 and 9 Mar 2029", "0", "no", "START", "AGREE"]:
        chat.handle("up", m, today=T)
    replies = chat.handle_file("up", name, data, doc_id=doc_id, today=T)
    assert replies and all(isinstance(r, str) for r in replies)


@pytest.fixture()
def chat_factory(brain, tmp_path_factory):
    from visa_agent.collection.store import DocumentStore
    from visa_agent.conversation.flow import DiscoveryChat, SessionStore

    def make():
        root = tmp_path_factory.mktemp("fz")
        docs = DocumentStore(root)
        return DiscoveryChat(brain, store=SessionStore(root / "s", fernet=docs.fernet), doc_store=docs)
    return make


def test_http_api_never_returns_500_on_odd_input():
    from visa_agent.api import app
    client = TestClient(app, raise_server_exceptions=False)
    odd = ["", " ", "\x00", "a" * 5000, "<script>alert(1)</script>", "' OR 1=1 --", "{{7*7}}", "NEW", "हिंदी", "DELETE", "booked 31 Feb 2027"]
    for text in odd:
        r = client.post("/chat", json={"user_id": "web-oddinputs000010000", "text": text})
        assert r.status_code in (200, 422), (text, r.status_code)
    bad = [("/chat", {"user_id": "", "text": "hi"}), ("/chat", {"text": "hi"}), ("/chat", {"user_id": "x" * 500, "text": "hi"})]
    for path, body in bad:
        assert client.post(path, json=body).status_code in (404, 422)   # not a web session id
    for path in ["/updates?user_id=", "/updates", "/my/pack?user_id=a&key=b", "/destinations", "/countries", "/cron/x",
                 "/expert/cases", "/expert/cases/a/docs/b/file", "/nope", "/app", "/classic"]:
        assert client.get(path).status_code < 500, path
    r = client.post("/upload", data={"user_id": "web-oddinputs000010000"}, files={"file": ("a.pdf", b"%PDF-1.7 broken", "application/pdf")})
    assert r.status_code == 200
    r = client.post("/upload", data={"user_id": "web-oddinputs000010000", "doc_id": "../../x"}, files={"file": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code < 500


MRZ_ALPHABET = string.ascii_uppercase + string.digits + "<"


@SETTINGS
@given(st.text(alphabet=MRZ_ALPHABET + "|«‹?!.-/ abc", min_size=44, max_size=44),
       st.text(alphabet=MRZ_ALPHABET + "|«‹?!.-/ abc", min_size=43, max_size=45))
def test_strip_shaped_garbage_never_crashes(l1, l2):
    """44-character lines with stray symbols (what a vision model or OCR may produce)."""
    from visa_agent.collection.passport import parse_with_repair
    from visa_agent.llm import vision
    try:
        parse_with_repair("P<IND" + l1[5:], l2, today=T)
    except MRZError:
        pass
    v = vision.verify_passport({"is_passport": True, "mrz_line1": "P<IND" + l1[5:], "mrz_line2": l2}, today=T)
    assert isinstance(v["verified"], bool)
