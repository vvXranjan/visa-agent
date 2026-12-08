"""The Postgres backend (used on Vercel). Runs only when a test database is given:

    VISA_AGENT_TEST_DATABASE_URL=postgresql://localhost/visa_test pytest tests/test_postgres.py
"""
import os

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

URL = os.environ.get("VISA_AGENT_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="set VISA_AGENT_TEST_DATABASE_URL to run")


@pytest.fixture()
def pg(monkeypatch):
    from visa_agent import db
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("VISA_AGENT_DATA_KEY", Fernet.generate_key().decode())
    db.Postgres.reset()
    db.Postgres.execute("DROP TABLE IF EXISTS sessions, documents, kv, seen_once")
    db.Postgres.reset()                       # next call recreates the schema
    yield db
    db.Postgres.reset()


def test_sessions_are_encrypted_at_rest(pg):
    from visa_agent.conversation.flow import DiscoveryChat, PostgresSessionStore
    from visa_agent.rules_brain.loader import RulesBrain
    chat = DiscoveryChat(RulesBrain.load())
    assert isinstance(chat.store, PostgresSessionStore)
    chat.handle("pg1", "NEW")
    chat.handle("pg1", "France 5")
    s = chat.store.get("pg1")
    assert s.step == "dates"
    raw = bytes(pg.Postgres.execute("SELECT blob FROM sessions WHERE user_id = 'pg1'").fetchone()[0])
    assert raw.startswith(b"gAAAAA") and b"\"step\"" not in raw   # quotes never appear in Fernet output
    assert [x.user_id for x in chat.store.all()] == ["pg1"]
    chat.store.delete("pg1")
    assert chat.store.get("pg1").step != "dates"


def test_documents_round_trip_and_delete_by_case(pg):
    from visa_agent.collection.store import PostgresDocumentStore, make_document_store
    store = make_document_store()
    assert isinstance(store, PostgresDocumentStore)
    meta = store.put("case/1", "passport", "scan.PDF", b"%PDF secret")
    assert meta["path"] == "cases/case_1/passport.pdf.enc" and meta["bytes"] == 11
    assert store.get(meta["path"]) == b"%PDF secret"
    raw = bytes(pg.Postgres.execute("SELECT blob FROM documents").fetchone()[0])
    assert b"%PDF" not in raw
    store.put("case/1", "photo", "me.png", b"img")
    store.put("other", "photo", "me.png", b"img")
    assert store.delete_case("case/1") == 2
    with pytest.raises(FileNotFoundError):
        store.get(meta["path"])


def test_slot_board_and_once_keys_shared_across_instances(pg):
    from visa_agent.appointments.board import SlotBoard
    SlotBoard().add("FR", "Delhi", "2030-01-08", "Priya", "seen on VFS")
    assert [r["city"] for r in SlotBoard().all(today=None)] == ["Delhi"]   # a fresh instance sees it
    assert pg.first_time("wa:abc") is True
    assert pg.first_time("wa:abc") is False


def test_api_on_postgres_with_cron(pg, monkeypatch):
    from visa_agent import api
    monkeypatch.setattr(api, "_chat", None)
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    client = TestClient(api.app)
    assert client.get("/health").json()["storage"] == "postgres"
    r = client.post("/chat", json={"user_id": "web-postgres0000010000", "text": "NEW"}).json()
    assert r["step"] == "stops"
    assert client.get("/cron/purge").status_code == 401
    assert client.get("/cron/purge", headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = client.get("/cron/purge", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200 and ok.json() == {"purge": {"cases_deleted": 0}}
