import pytest

from visa_agent.orchestrator.case import Case, State, TransitionError


def test_happy_path_embassy_visa():
    c = Case(customer_id="cust1", destination="SCHENGEN")
    for to, actor in [
        (State.DISCOVERED, "agent:discovery"),
        (State.COLLECTING, "agent:collection"),
        (State.DOCS_COMPLETE, "agent:collection"),
        (State.IN_REVIEW, "agent:orchestrator"),
        (State.READY_TO_FILE, "human:expert1"),
        (State.SLOT_BOOKED, "customer"),
        (State.SUBMITTED, "agent:submission"),
        (State.BIOMETRICS_DONE, "agent:tracking"),
        (State.APPROVED, "agent:tracking"),
        (State.DELIVERED, "agent:tracking"),
        (State.CLOSED, "agent:orchestrator"),
    ]:
        c.move(to, actor)
    assert c.state == State.CLOSED
    assert len(c.history) == 11


def test_agent_cannot_sign_off():
    c = Case(customer_id="c", destination="AE")
    c.move(State.DISCOVERED, "agent:discovery").move(State.COLLECTING, "agent:collection")
    c.move(State.DOCS_COMPLETE, "agent:collection").move(State.IN_REVIEW, "agent:orchestrator")
    with pytest.raises(TransitionError):
        c.move(State.READY_TO_FILE, "agent:submission")


def test_cannot_skip_states():
    c = Case(customer_id="c", destination="AE")
    with pytest.raises(TransitionError):
        c.move(State.SUBMITTED, "agent:submission")
