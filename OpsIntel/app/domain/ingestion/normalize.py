"""Strict typed JSON/CSV normalization. No database writes or analysis."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import csv
import hashlib

from . import validation as v
from app.domain.telemetry.metrics import (
    CANONICAL_BY_KEY, REPRESENTATIONS, validate_representation, validate_scalar,
)

SCHEMA_VERSION = 1
# A field cannot exceed the already validated 1 MiB file; business field
# validators set the actual key/text/numeric rules. Avoid the csv module's
# unrelated smaller process-default field limit.
csv.field_size_limit(v.MAX_PAYLOAD_BYTES)
CSV_HEADER = (
    "service_key", "metric_key", "representation", "event_at", "window_start",
    "scalar_value", "numerator_count", "denominator_count", "total_value",
    "sample_count", "external_event_key",
)
METRIC_FIELDS = ("window_start", "scalar_value", "numerator_count", "denominator_count",
                 "total_value", "sample_count")
METRIC_REQUIRED = {
    "gauge": ("scalar_value",),
    "reported_point": ("scalar_value",),
    "count_ratio": ("window_start", "numerator_count", "denominator_count"),
    "sample_mean": ("window_start", "total_value", "sample_count"),
}
EVENT_KINDS = ("metric", "log", "deployment", "operational")


def digest(document):
    return hashlib.sha256(v.canonical_json(document)).hexdigest()


def _decimal_identity(value):
    """Exact decimal identity independent of exponent spelling/trailing zeros.

    No Decimal.normalize() (it rounds using the active precision context).
    Only finite, range-checked decimals arrive here.
    """
    if value is None:
        return None
    if value.is_zero():
        return "0"
    sign, digits, exp = value.as_tuple()
    digits = list(digits)
    while digits[-1] == 0:
        digits.pop()
        exp += 1
    return ("-" if sign else "") + "".join(map(str, digits)) + "e" + str(exp)


@dataclass(frozen=True)
class MetricData:
    metric_key: str
    representation: str
    window_start: datetime | None = None
    scalar_value: float | None = None
    numerator_count: int | None = None
    denominator_count: int | None = None
    total_value: float | None = None
    sample_count: int | None = None
    # Exact source decimals for domain validation before storage rounding.
    # These are in-memory only; no additional columns.
    exact_scalar: Decimal | None = None
    exact_total: Decimal | None = None

    def document(self, *, batch_identity=False):
        return {
            "metric_key": self.metric_key,
            "representation": self.representation,
            "window_start": None if self.window_start is None else v.utc_text(self.window_start),
            "scalar_value": _decimal_identity(self.exact_scalar) if batch_identity else self.scalar_value,
            "numerator_count": self.numerator_count,
            "denominator_count": self.denominator_count,
            "total_value": _decimal_identity(self.exact_total) if batch_identity else self.total_value,
            "sample_count": self.sample_count,
        }


@dataclass(frozen=True)
class LogData:
    level: str
    message: str
    error_code: str | None
    trace_id: str | None
    context: v.FrozenObject | None

    def document(self, **_):
        return {"level": self.level, "message": self.message, "error_code": self.error_code,
                "trace_id": self.trace_id, "context": None if self.context is None else self.context.mapping()}


@dataclass(frozen=True)
class DeploymentData:
    version: str
    deployment_status: str | None
    previous_version: str | None
    change_ref: str | None
    summary: str | None
    metadata: v.FrozenObject | None

    def document(self, **_):
        return {"version": self.version, "deployment_status": self.deployment_status,
                "previous_version": self.previous_version, "change_ref": self.change_ref,
                "summary": self.summary, "metadata": None if self.metadata is None else self.metadata.mapping()}


@dataclass(frozen=True)
class OperationalData:
    event_type: str
    summary: str
    severity: str | None
    context: v.FrozenObject | None

    def document(self, **_):
        return {"event_type": self.event_type, "summary": self.summary, "severity": self.severity,
                "context": None if self.context is None else self.context.mapping()}


Payload = MetricData | LogData | DeploymentData | OperationalData


@dataclass(frozen=True)
class NormalizedRecord:
    service_key: str
    external_event_key: str
    kind: str
    event_at: datetime
    data: Payload

    def document(self, *, batch_identity=False):
        return {"service_key": self.service_key, "external_event_key": self.external_event_key,
                "kind": self.kind, "event_at": v.utc_text(self.event_at),
                "data": self.data.document(batch_identity=batch_identity)}


@dataclass(frozen=True)
class NormalizedBatch:
    dataset_id: int
    source_key: str
    batch_key: str
    records: tuple[NormalizedRecord, ...]
    schema_version: int = SCHEMA_VERSION

    def canonical_document(self):
        # Batch key is the separately scoped replay identity, not its content.
        # Multiplicity/order are deliberately retained; do not collapse duplicates.
        return {"schema_version": self.schema_version, "dataset_id": self.dataset_id,
                "source_key": self.source_key,
                "records": [r.document(batch_identity=True) for r in self.records]}

    @property
    def payload_digest(self):
        return digest(self.canonical_document())


def _optional_text(data, key, field, limit, *, preserve=False):
    return v.text_value(data.get(key), v.path(field, key), limit, optional=True, preserve=preserve)


def _optional_enum(data, key, field, allowed):
    value = data.get(key)
    return None if value is None else v.choice(value, allowed, v.path(field, key))


def _metric(data, event_at, field):
    p = lambda key: v.path(field, key)
    v.fields(data, ("metric_key", "representation"), METRIC_FIELDS, field=field)
    metric_key = v.slug(data["metric_key"], p("metric_key"))
    rep = v.choice(data["representation"], REPRESENTATIONS, p("representation"))
    required = METRIC_REQUIRED[rep]
    for key in METRIC_FIELDS:
        if key in required:
            if data.get(key) is None:
                v.fail(p(key), "Required measurement field is missing or null.")
        elif data.get(key) is not None:
            v.fail(p(key), "Measurement field is incompatible with representation.")
    window_start = None
    scalar_value = exact_scalar = total_value = exact_total = None
    numerator = denominator = samples = None
    if "scalar_value" in required:
        exact_scalar = v.exact_decimal(data["scalar_value"], p("scalar_value"))
        scalar_value = v.binary64(exact_scalar, p("scalar_value"))
        if rep == "reported_point" and exact_scalar < 0:
            # Both approved reported semantics represent nonnegative values.
            v.fail(p("scalar_value"), "Reported value must be nonnegative.")
    else:
        window_start = v.timestamp(data["window_start"], p("window_start"))
        if window_start >= event_at:
            v.fail(p("window_start"), "Interval start must precede event end.")
        if rep == "count_ratio":
            numerator = v.count(data["numerator_count"], p("numerator_count"))
            denominator = v.count(data["denominator_count"], p("denominator_count"))
            if numerator > denominator:
                v.fail(p("numerator_count"), "Numerator must not exceed denominator.")
        else:
            exact_total = v.exact_decimal(data["total_value"], p("total_value"))
            total_value = v.binary64(exact_total, p("total_value"))
            samples = v.count(data["sample_count"], p("sample_count"))
            if exact_total < 0 or (samples == 0 and not exact_total.is_zero()):
                v.fail(p("total_value"), "Total must be nonnegative and zero when sample count is zero.")
    definition = CANONICAL_BY_KEY.get(metric_key)
    if definition:
        validate_representation(definition.semantic_kind, rep, p("representation"))
        if exact_scalar is not None:
            validate_scalar(metric_key, definition.semantic_kind, exact_scalar, scalar_value, p("scalar_value"))
    return MetricData(metric_key, rep, window_start, scalar_value, numerator, denominator,
                      total_value, samples, exact_scalar, exact_total)


def _log(data, field):
    v.fields(data, ("level", "message"), ("error_code", "trace_id", "context"), field=field)
    return LogData(
        v.choice(data["level"], ("debug", "info", "warning", "error", "critical"), v.path(field, "level")),
        v.text_value(data["message"], v.path(field, "message"), 4096, preserve=True),
        _optional_text(data, "error_code", field, 128, preserve=True),
        _optional_text(data, "trace_id", field, 128, preserve=True),
        v.json_object(data.get("context"), v.path(field, "context")),
    )


def _deployment(data, field):
    v.fields(data, ("version",), ("deployment_status", "previous_version", "change_ref", "summary", "metadata"), field=field)
    return DeploymentData(
        v.text_value(data["version"], v.path(field, "version"), 128),
        _optional_enum(data, "deployment_status", field, ("succeeded", "failed", "in_progress", "unknown")),
        _optional_text(data, "previous_version", field, 128),
        _optional_text(data, "change_ref", field, 128),
        _optional_text(data, "summary", field, 2000),
        v.json_object(data.get("metadata"), v.path(field, "metadata")),
    )


def _operational(data, field):
    v.fields(data, ("event_type", "summary"), ("severity", "context"), field=field)
    return OperationalData(
        v.slug(data["event_type"], v.path(field, "event_type")),
        v.text_value(data["summary"], v.path(field, "summary"), 2000),
        _optional_enum(data, "severity", field, ("low", "medium", "high", "critical")),
        v.json_object(data.get("context"), v.path(field, "context")),
    )


def _record(record, index):
    field = f"records[{index}]"
    v.fields(record, ("service_key", "external_event_key", "kind", "event_at", "data"), field=field)
    service_key = v.slug(record["service_key"], v.path(field, "service_key"))
    key = v.opaque_key(record["external_event_key"], v.path(field, "external_event_key"))
    kind = v.choice(record["kind"], EVENT_KINDS, v.path(field, "kind"))
    event_at = v.timestamp(record["event_at"], v.path(field, "event_at"))
    dfield = v.path(field, "data")
    data = (_metric(record["data"], event_at, dfield) if kind == "metric" else
            {"log": _log, "deployment": _deployment, "operational": _operational}[kind](record["data"], dfield))
    return NormalizedRecord(service_key, key, kind, event_at, data)


def parse_json_batch(raw: bytes, *, dataset_id: int) -> NormalizedBatch:
    dataset_id = v.internal_id(dataset_id, "dataset_id")
    body = v.strict_json(raw)
    v.fields(body, ("schema_version", "dataset_id", "source_key", "batch_key", "records"))
    if type(body["schema_version"]) is not int or body["schema_version"] != SCHEMA_VERSION:
        v.fail("schema_version", "Unsupported schema version.", "unsupported_schema_version")
    if v.decimal_id(body["dataset_id"], "dataset_id") != dataset_id:
        v.fail("dataset_id", "Payload does not match selected dataset.")
    source = v.slug(body["source_key"], "source_key")
    key = v.opaque_key(body["batch_key"], "batch_key")
    records = body["records"]
    if type(records) is not list or not records:
        v.fail("records", "Expected a nonempty array of records.")
    if len(records) > v.MAX_RECORDS:
        v.fail("records", "Record count exceeds 5,000.", "record_limit_exceeded")
    return NormalizedBatch(dataset_id, source, key, tuple(_record(r, i) for i, r in enumerate(records)))


def _csv_line(line, field):
    """Reject stray quotes inside unquoted cells (csv.reader alone allows them).

    No multiline field is valid for this metric-only adapter: business fields
    reject controls. The scanner enforces quoting syntax; csv.reader decodes it.
    """
    state = "start"
    for char in line:
        if state == "start":
            state = "quoted" if char == '"' else "start" if char == "," else "unquoted"
        elif state == "unquoted":
            if char == '"':
                v.fail(field, "Unexpected quote in unquoted CSV cell.", "malformed_csv")
            if char == ",":
                state = "start"
        elif state == "quoted":
            if char == '"':
                state = "after_quote"
        else:  # after_quote: either escaped quote or delimiter/end of row
            if char == '"':
                state = "quoted"
            elif char == ",":
                state = "start"
            else:
                v.fail(field, "Unexpected character following closing quote.", "malformed_csv")
    if state == "quoted":
        v.fail(field, "Unterminated or multiline CSV cell.", "malformed_csv")
    try:
        return next(csv.reader([line], strict=True))
    except (csv.Error, StopIteration):
        v.fail(field, "Malformed CSV record.", "malformed_csv")


def csv_event_key(dataset_id, source_key, service_key, metric_key, representation, event_at):
    """Versioned deterministic key for the canonical stream/time slot."""
    return "csv-v1:" + digest({"dataset_id": dataset_id, "source_key": source_key,
                               "service_key": service_key, "metric_key": metric_key,
                               "representation": representation, "event_at": v.utc_text(event_at)})


def parse_csv_batch(raw: bytes, *, dataset_id: int, source_key: str, batch_key: str) -> NormalizedBatch:
    dataset_id = v.internal_id(dataset_id, "dataset_id")
    source_key = v.slug(source_key, "source_key")
    batch_key = v.opaque_key(batch_key, "batch_key")
    text = v.decode_payload(raw, field="file").replace("\r\n", "\n")
    if any(v.has_control(c) for c in text if c != "\n"):
        v.fail("file", "Unsupported CSV control character or line ending.", "malformed_csv")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # one terminal newline is allowed
    if not lines or tuple(_csv_line(lines[0], "header")) != CSV_HEADER:
        v.fail("header", "CSV header must match the exact ordered metric template.", "malformed_csv")
    if len(lines) == 1:
        v.fail("records", "Expected at least one CSV data record.")
    if len(lines) - 1 > v.MAX_RECORDS:
        v.fail("records", "Record count exceeds 5,000.", "record_limit_exceeded")
    records = []
    for index, line in enumerate(lines[1:]):
        field = f"records[{index}]"
        if not line:
            v.fail(field, "Empty CSV data record.", "malformed_csv")
        cells = _csv_line(line, field)
        if len(cells) != len(CSV_HEADER):
            v.fail(field, "CSV record does not match header width.", "malformed_csv")
        row = dict(zip(CSV_HEADER, cells, strict=True))
        service_key = v.slug(row["service_key"], v.path(field, "service_key"))
        event_at = v.timestamp(row["event_at"].strip(), v.path(field, "event_at"))
        data = {"metric_key": row["metric_key"], "representation": row["representation"].strip()}
        for key in METRIC_FIELDS:
            value = row[key].strip()
            if not value:
                data[key] = None
            elif key in ("scalar_value", "total_value"):
                data[key] = v.csv_number(value, f"{field}.data.{key}")
            else:
                data[key] = value
        metric = _metric(data, event_at, v.path(field, "data"))
        key = (csv_event_key(dataset_id, source_key, service_key, metric.metric_key,
                             metric.representation, event_at)
               if row["external_event_key"] == "" else
               v.opaque_key(row["external_event_key"], v.path(field, "external_event_key")))
        records.append(NormalizedRecord(service_key, key, "metric", event_at, metric))
    return NormalizedBatch(dataset_id, source_key, batch_key, tuple(records))
