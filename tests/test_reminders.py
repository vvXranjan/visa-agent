from datetime import date, timedelta

import pytest

from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat
from visa_agent.journey import reminders

from test_collection import T
from test_phase2 import approved_case


@pytest.fixture()
def chat(brain, tmp_path):
    return DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))


def test_missing_documents_nudge_once_per_window(chat):
    for m in ["hi", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no", "START", "AGREE"]:
        chat.handle("r1", m, today=T)
    today = date.today()
    assert reminders.run(chat, today=today) == 0                         # not idle yet
    later = today + timedelta(days=3)
    assert reminders.run(chat, today=later) == 1
    msg = chat.store.get("r1").outbox[-1]
    assert "we still need Passport" in msg and "more" in msg
    assert reminders.run(chat, today=later) == 0                         # same window: nothing new


def test_deadline_and_appointment_reminders(chat):
    s = approved_case(chat, "r2")                                       # Germany, leaves 1 Jun 2027
    latest = date.fromisoformat(s.last_result["authorisations"][0]["timeline"]["latest_submit"])
    n = reminders.run(chat, today=latest - timedelta(days=5))
    texts = chat.store.get("r2").outbox
    assert n >= 1 and any("last day to submit" in t and "5 days" in t for t in texts)

    chat.handle("r2", "Mumbai", today=T)
    chat.handle("r2", "booked 12 Jan 2027", today=T)
    assert reminders.run(chat, today=date(2027, 1, 10)) == 0
    assert reminders.run(chat, today=date(2027, 1, 11)) == 1
    assert "appointment is tomorrow, Tuesday 12 Jan, in Mumbai" in chat.store.get("r2").outbox[-1]
    assert reminders.run(chat, today=date(2027, 1, 11)) == 0
