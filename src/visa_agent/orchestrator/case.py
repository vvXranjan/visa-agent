"""Case state machine. Every application is one Case moving through fixed states.

Agents never set a state directly: they fire an event, and the case checks the
move is allowed. Every move is logged with who did it and why, so a customer
or an auditor can see the full history.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class State(str, Enum):
    LEAD = "lead"
    DISCOVERED = "discovered"            # verdict given
    COLLECTING = "collecting"            # documents coming in
    DOCS_COMPLETE = "docs_complete"      # all checks pass or warned
    IN_REVIEW = "in_review"              # human expert reviewing
    READY_TO_FILE = "ready_to_file"      # expert signed off
    SLOT_BOOKED = "slot_booked"          # customer booked appointment (embassy visas)
    SUBMITTED = "submitted"
    BIOMETRICS_DONE = "biometrics_done"
    MORE_INFO_REQUESTED = "more_info_requested"
    APPROVED = "approved"
    REFUSED = "refused"
    DELIVERED = "delivered"              # passport / eVisa in customer's hands
    CLOSED = "closed"                    # done, data deletion scheduled
    CANCELLED = "cancelled"


ALLOWED: dict[State, set[State]] = {
    State.LEAD: {State.DISCOVERED, State.CANCELLED},
    State.DISCOVERED: {State.COLLECTING, State.CANCELLED},
    State.COLLECTING: {State.DOCS_COMPLETE, State.CANCELLED},
    State.DOCS_COMPLETE: {State.IN_REVIEW, State.COLLECTING, State.CANCELLED},
    State.IN_REVIEW: {State.READY_TO_FILE, State.COLLECTING, State.CANCELLED},
    State.READY_TO_FILE: {State.SLOT_BOOKED, State.SUBMITTED, State.CANCELLED},  # e-visas skip the slot
    State.SLOT_BOOKED: {State.SUBMITTED, State.READY_TO_FILE, State.CANCELLED},
    State.SUBMITTED: {State.BIOMETRICS_DONE, State.MORE_INFO_REQUESTED, State.APPROVED, State.REFUSED},
    State.BIOMETRICS_DONE: {State.MORE_INFO_REQUESTED, State.APPROVED, State.REFUSED},
    State.MORE_INFO_REQUESTED: {State.SUBMITTED, State.APPROVED, State.REFUSED},
    State.APPROVED: {State.DELIVERED},
    State.REFUSED: {State.CLOSED, State.LEAD},   # reapply starts a fresh discovery
    State.DELIVERED: {State.CLOSED},
    State.CLOSED: set(),
    State.CANCELLED: set(),
}

# Moving into these states needs a human (not an agent) as the actor.
HUMAN_ONLY = {State.READY_TO_FILE}


class TransitionError(ValueError):
    pass


class Event(BaseModel):
    at: datetime
    from_state: State
    to_state: State
    actor: str          # "agent:discovery", "human:priya", "customer"
    note: str = ""


class Case(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    customer_id: str
    destination: str
    state: State = State.LEAD
    rule_versions: list[str] = Field(default_factory=list)
    history: list[Event] = Field(default_factory=list)

    def move(self, to: State, actor: str, note: str = "", at: Optional[datetime] = None) -> "Case":
        if to not in ALLOWED[self.state]:
            raise TransitionError(f"cannot move case {self.id} from {self.state.value} to {to.value}")
        if to in HUMAN_ONLY and not actor.startswith("human:"):
            raise TransitionError(f"moving to {to.value} needs a human reviewer, not {actor}")
        self.history.append(Event(at=at or datetime.now(timezone.utc), from_state=self.state,
                                  to_state=to, actor=actor, note=note))
        self.state = to
        return self

    def can_move(self, to: State) -> bool:
        return to in ALLOWED[self.state]
