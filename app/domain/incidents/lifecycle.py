"""G4.1 human workflow rules, independent of engine qualification and health."""
from dataclasses import dataclass
from datetime import datetime

from app.domain.ingestion import validation as v

ACTIONS = ("acknowledge", "start", "resolve")
EVENT_ACTION = {"acknowledge": "acknowledged", "start": "started", "resolve": "resolved"}


@dataclass(frozen=True)
class Command:
    action: str
    expected_lifecycle_version: int
    observed_revision_id: int
    command_key: str
    note: str | None

    @classmethod
    def parse(cls, body):
        """Strict command object; decimal string identity/version at body boundary."""
        v.fields(body, ("action", "expected_lifecycle_version", "observed_revision_id", "command_key"), ("note",))
        action = v.choice(body["action"], ACTIONS, "action")
        version = v.decimal_id(body["expected_lifecycle_version"], "expected_lifecycle_version")
        revision = v.decimal_id(body["observed_revision_id"], "observed_revision_id")
        key = v.opaque_key(body["command_key"], "command_key")
        note = v.text_value(body.get("note"), "note", 2000, optional=True)
        if action == "resolve" and note is None:
            v.fail("note", "A nonblank resolution note is required.")
        return cls(action, version, revision, key, note)

    def matches(self, event):
        return (event["action"], event["sequence_no"] - 1, event["observed_revision_id"], event["note"]) == (
            EVENT_ACTION[self.action], self.expected_lifecycle_version, self.observed_revision_id, self.note)


def allowed(status, acknowledged_at):
    if status == "open":
        return ACTIONS if acknowledged_at is None else ("start", "resolve")
    if status == "in_progress":
        return ("resolve",)
    if status == "resolved":
        return ()
    raise ValueError("Unknown lifecycle status.")


@dataclass(frozen=True)
class Transition:
    event_action: str
    from_status: str
    to_status: str
    acknowledged_at: datetime | None
    resolved_at: datetime | None


def transition(status, acknowledged_at, resolved_at, action, at):
    """Only valid human action advances workflow; never infer recovery."""
    if action not in allowed(status, acknowledged_at):
        if action == "acknowledge" and status != "resolved" and acknowledged_at is not None:
            v.fail("action", "Incident is already acknowledged.", "already_acknowledged")
        v.fail("action", "Action is not allowed for the current incident status.", "invalid_transition")
    if action == "acknowledge":
        return Transition("acknowledged", status, "open", at, resolved_at)
    if action == "start":
        return Transition("started", status, "in_progress", acknowledged_at if acknowledged_at is not None else at, resolved_at)
    return Transition("resolved", status, "resolved", acknowledged_at, at)
