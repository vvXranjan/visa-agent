from datetime import date

import pytest

from visa_agent.discovery.engine import DiscoveryEngine
from visa_agent.models import TripRequest
from visa_agent.rules_brain.loader import RulesBrain

TODAY = date(2026, 12, 6)


@pytest.fixture(autouse=True)
def _isolated_data(tmp_path, monkeypatch):
    """Never write test sessions or files into the real data/ folder."""
    monkeypatch.setenv("VISA_AGENT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("VISA_AGENT_SESSION_DIR", raising=False)
    # Tests never call a real model, even when the shell has one configured (it would be slow and flaky).
    for name in ("VISA_AGENT_VISION_URL", "VISA_AGENT_VISION_MODEL", "VISA_AGENT_VISION_KEY", "ANTHROPIC_API_KEY",
                 "DATABASE_URL", "POSTGRES_URL", "VERCEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def brain() -> RulesBrain:
    return RulesBrain.load(strict=False)


@pytest.fixture()
def engine(brain) -> DiscoveryEngine:
    return DiscoveryEngine(brain)


def trip(**over) -> TripRequest:
    base = {
        "passport": {"nationality": "IN", "issued": "2019-03-10", "expires": "2029-03-09", "blank_pages": 10},
        "stops": [{"country": "FR", "nights": 5, "order": 1}],
        "depart": "2027-05-10",
        "return": "2027-05-15",
        "purpose": "tourism",
        "employment": "salaried",
        "age": 30,
        "today": TODAY.isoformat(),
    }
    base.update(over)
    return TripRequest.model_validate(base)
