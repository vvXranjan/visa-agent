from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat
from visa_agent.llm import claude

from test_collection import T


def test_off_without_key(monkeypatch, brain, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    chat.handle("l0", "hi", today=T)
    assert "don't know" in chat.handle("l0", "somewhere magical for 3 nights", today=T)[0]


def test_messy_answer_is_normalized_then_checked(monkeypatch, brain, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    calls = []
    def fake(system, user, max_tokens=300):
        calls.append(user)
        return "France 7, Switzerland 3"
    monkeypatch.setattr(claude, "call", fake)
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    chat.handle("l1", "hi", today=T)
    r = chat.handle("l1", "a week in paris then 3 days zurich", today=T)
    assert "When do you leave" in r[0]
    assert [list(x) for x in chat.store.get("l1").data["stops"]] == [["FR", 7], ["CH", 3]]


def test_bad_normalization_is_rejected_by_parser(monkeypatch, brain, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(claude, "call", lambda *a, **k: "Narnia 3")       # Claude can't sneak in junk
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    chat.handle("l2", "hi", today=T)
    r = chat.handle("l2", "somewhere magical for 3 nights", today=T)
    assert "don't know" in r[0]
    assert "stops" not in chat.store.get("l2").data


def test_question_gets_grounded_answer(monkeypatch, brain, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    seen = {}
    def fake(system, user, max_tokens=300):
        if "Format:" in user:
            return "UNKNOWN"
        seen["user"] = user
        return "Yes. Schengen needs travel insurance with at least EUR 30,000 cover."
    monkeypatch.setattr(claude, "call", fake)
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    for m in ["hi", "France 5"]:
        chat.handle("l3", m, today=T)
    r = chat.handle("l3", "Do I need travel insurance?", today=T)
    assert "30,000" in r[0] and "Our visa expert checks every file" in r[0]
    assert "When do you leave" in r[0]                                     # then the same question again
    assert "id: in-schengen" in seen["user"]                               # rules were in the prompt
