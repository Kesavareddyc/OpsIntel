"""Typed factual nonmetric context from the same accepted input snapshot."""
from dataclasses import dataclass

from app.domain.ingestion.validation import FrozenObject, has_control
from app.domain.telemetry.observations import EventRef


@dataclass(frozen=True)
class ContextEvent:
    ref: EventRef
    kind: str
    context: FrozenObject | None = None
    version: str | None = None
    change_ref: str | None = None
    event_type: str | None = None

    def __post_init__(self):
        if self.kind == "deployment":
            if not self.version or self.event_type is not None:
                raise ValueError("Invalid deployment context.")
        elif self.kind == "operational":
            if not self.event_type or self.version is not None or self.change_ref is not None:
                raise ValueError("Invalid operational context.")
        else:
            raise ValueError("Unknown context kind.")

    @property
    def is_change(self):
        return self.kind == "deployment" or self.event_type == "config_change"


def exact_attribute(context, field):
    """Nonblank literal version/change ref; no fuzzy match or case folding."""
    value = context.mapping().get(field) if context is not None else None
    return value if type(value) is str and value.strip() and not has_control(value) else None
