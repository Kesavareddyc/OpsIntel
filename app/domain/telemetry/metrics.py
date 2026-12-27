"""Locked metric catalog, semantic/representation compatibility and numeric domains."""
from dataclasses import dataclass
from decimal import Decimal
from app.domain.ingestion.validation import fail

SEMANTICS = {
    "gauge": frozenset({"gauge"}),
    "mean_duration": frozenset({"sample_mean", "reported_point"}),
    "count_ratio": frozenset({"count_ratio", "reported_point"}),
}
REPRESENTATIONS = frozenset().union(*SEMANTICS.values())


@dataclass(frozen=True)
class Definition:
    metric_key: str
    display_name: str
    unit: str
    semantic_kind: str
    description: str | None
    definition_version: int = 1

    def identity(self):
        return {"metric_key": self.metric_key, "unit": self.unit,
                "semantic_kind": self.semantic_kind, "definition_version": self.definition_version}


CANONICAL = (
    Definition("cpu_usage", "CPU Usage", "percent", "gauge", "Timestamped CPU utilization, 0–100 percent."),
    Definition("response_time", "Response Time", "ms", "mean_duration",
               "Elapsed milliseconds summed over measured terminal request attempts, successful and failed; count only attempts with measured duration. Exclude missing durations and incomplete attempts. Do not copy error-rate counts. Reported points are unweighted."),
    Definition("error_rate", "Error Rate", "percent", "count_ratio",
               "Eligible attempts are terminal 2xx/3xx/4xx/5xx and terminal application/transport failures or timeouts at the service boundary; exclude incomplete requests and non-request health probes. Failed numerator: 5xx, uncaught terminal application/transport errors and timeouts, counted once per attempt; ordinary 4xx denominator only. Retries are separate attempts. Reported points are unweighted."),
    Definition("db_connections", "DB Connections", "count", "gauge",
               "Timestamped observed used database connections, a nonnegative integer count; no capacity inferred."),
)
CANONICAL_BY_KEY = {d.metric_key: d for d in CANONICAL}


def validate_unit(semantic_kind, unit, field):
    expected = {"mean_duration": "ms", "count_ratio": "percent"}.get(semantic_kind)
    if expected is not None and unit != expected:
        fail(field, "Unit is incompatible with the metric semantic kind.", "unsupported_semantic")


def validate_representation(semantic_kind, representation, field):
    if representation not in SEMANTICS.get(semantic_kind, ()):
        fail(field, "Representation is incompatible with the metric semantic kind.", "unsupported_semantic")


def validate_scalar(metric_key, semantic_kind, exact: Decimal, storage: float, field):
    if metric_key == "cpu_usage" or semantic_kind == "count_ratio":
        if not 0 <= exact <= 100:
            fail(field, "Percentage must be between 0 and 100.")
    if semantic_kind == "mean_duration" and exact < 0:
        fail(field, "Duration must be nonnegative.")
    if metric_key == "db_connections":
        if exact < 0 or exact != exact.to_integral_value():
            fail(field, "Database connection gauge requires a nonnegative integer.")
        # Current approved scalar column is binary64. Do not silently round
        # a discrete count beyond its exact representable domain.
        if Decimal.from_float(storage) != exact:
            fail(field, "Database connection count cannot be represented exactly.")
