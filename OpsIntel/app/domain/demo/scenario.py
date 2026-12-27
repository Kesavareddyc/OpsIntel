"""Versioned synthetic raw telemetry for the approved G1.6 scenario.

No derived intelligence, wall-clock dependence, global RNG or external calls.
"""
from datetime import datetime, timedelta, timezone
import hashlib

from app.domain.ingestion import validation as v

SCENARIO = "operations_incident_v1"
VERSION = "1"
DEFAULT_SEED = 42
MAX_SEED = 2**31 - 1
ANCHOR = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
MINUTES = 2880
SOURCE_KEY = "local-demo"
SERVICES = (
    ("order-service", "Order Service"),
    ("payment-service", "Payment Service"),
    ("user-service", "User Service"),
    ("web-service", "Web Service"),
)
CORE = (("cpu_usage", "gauge"), ("error_rate", "count_ratio"), ("response_time", "sample_mean"))
METRIC_COUNT = MINUTES * 13
EVENT_COUNT = METRIC_COUNT + 8
TARGET_BATCH_RECORDS = 1000


def streams(service_key):
    return CORE + (("db_connections", "gauge"),) if service_key == "order-service" else CORE


def validate_seed(seed):
    if type(seed) is not int or not 0 <= seed <= MAX_SEED:
        v.fail("seed", "Expected integer seed between 0 and 2147483647.")
    return seed


def _variation(seed, service, metric, minute, width):
    # SHA-256 avoids changes in random-library implementation or Python hash salt.
    material = f"{SCENARIO}:{VERSION}:{seed}:{service}:{metric}:{minute}".encode("ascii")
    return int.from_bytes(hashlib.sha256(material).digest()[:4], "big") % width


def _record(service, key, kind, end, data):
    return dict(service_key=service, external_event_key=f"demo-v{VERSION}-{key}",
                kind=kind, event_at=v.utc_text(end), data=data)


def iter_records(seed=DEFAULT_SEED):
    validate_seed(seed)
    for minute in range(MINUTES):
        offset = minute - (MINUTES - 1)
        end = ANCHOR + timedelta(minutes=offset)
        start = v.utc_text(end - timedelta(minutes=1))
        for service, _ in SERVICES:
            for key, rep in streams(service):
                data = dict(metric_key=key, representation=rep)
                if service == "order-service":
                    bad = offset >= -12
                    cpu, errors, latency, connections = (95, 350, 4500, 100) if bad else (25, 2, 120, 20)
                else:
                    baseline = {"payment-service": (28, 140), "user-service": (20, 100),
                                "web-service": (30, 110)}[service]
                    cpu = 85 if service == "web-service" and offset >= -4 else baseline[0] + _variation(seed, service, "cpu", minute, 5) - 2
                    errors = 1 + _variation(seed, service, "errors", minute, 3)
                    latency = baseline[1] + _variation(seed, service, "latency", minute, 11) - 5
                    connections = None
                if key == "cpu_usage":
                    data["scalar_value"] = cpu
                elif key == "db_connections":
                    data["scalar_value"] = connections
                elif key == "error_rate":
                    data.update(window_start=start, numerator_count=errors, denominator_count=1000)
                else:
                    data.update(window_start=start, total_value=latency * 1000, sample_count=1000)
                yield _record(service, f"{service}-{key}-{minute:04d}", "metric", end, data)
        if offset == -18:
            yield _record("order-service", "order-deploy", "deployment", end,
                          dict(version="v2.8.0", deployment_status="succeeded", previous_version="v2.7.0",
                               summary="Release v2.8.0 recorded."))
        if offset in (-12, -6, -1):
            yield _record("order-service", f"order-pool-{minute:04d}", "log", end,
                          dict(level="error", error_code="DB_POOL_EXHAUSTED",
                               message="Order database connection pool exhausted.",
                               context={"dependency": "orders-db", "pool": "primary"}))
        if offset in (-64, -61, -58):
            yield _record("payment-service", f"payment-error-{minute:04d}", "log", end,
                          dict(level="error", error_code="PAYMENT_RETRY_FAILED",
                               message="Payment worker retry failed.",
                               context={"component": "payment-worker"}))
        if offset == -10:
            yield _record("order-service", "order-dependency-warning", "operational", end,
                          dict(event_type="dependency_warning", summary="Database dependency warning reported.",
                               severity="medium", context={"dependency": "orders-db"}))


def iter_batches(dataset_id, seed=DEFAULT_SEED):
    """Serialize actual UTF-8 bytes before accepting a deterministic chunk."""
    v.internal_id(dataset_id, "dataset_id")
    validate_seed(seed)
    index = 0
    chunk = []

    def emit(records):
        nonlocal index
        key = f"demo-v{VERSION}-{index:04d}"
        payload = v.canonical_json(dict(schema_version=1, dataset_id=str(dataset_id),
                                         source_key=SOURCE_KEY, batch_key=key, records=records))
        if len(records) > v.MAX_RECORDS or len(payload) > v.MAX_PAYLOAD_BYTES:
            if len(records) == 1:
                v.fail("records", "Synthetic record exceeds approved batch cap.", "storage_conflict")
            middle = len(records) // 2
            yield from emit(records[:middle])
            yield from emit(records[middle:])
        else:
            index += 1
            yield payload

    for record in iter_records(seed):
        chunk.append(record)
        if len(chunk) == TARGET_BATCH_RECORDS:
            yield from emit(chunk)
            chunk = []
    if chunk:
        yield from emit(chunk)
