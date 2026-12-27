"""G3.5: independent audit of actual accepted and published intelligence.

No application mutations beyond existing public application services. All
database writes are confined to pytest's migrated temporary databases.
"""
from collections import Counter, defaultdict
from datetime import timedelta
import json
import math

import pytest
from sqlalchemy import select, text

from app.application.analysis import Analysis
from app.application.catalog import Catalog
from app.application.demo import Demo
from app.application.ingestion import Ingestion
from app.domain.demo import scenario
from app.domain.ingestion import validation as v
from app.persistence import schema as s
from test_catalog_g23 import choose, stream_body
from test_ingestion_g24 import rev
from test_publication_g34 import record, ratio, fault, push, run
from test_resolution_g23 import setup


RAW = (s.telemetry_events, s.metric_observations, s.log_events, s.deployments,
       s.operational_events, s.import_batches)
DERIVED = (s.analysis_runs, s.detected_signals, s.signal_evidence, s.incidents,
           s.incident_revisions, s.incident_evidence, s.cause_hypotheses,
           s.hypothesis_evidence, s.recommendations, s.recommendation_evidence,
           s.lifecycle_events)


def rows(db, d, tables):
    with db.transaction() as session:
        return {t.name: [dict(r) for r in session.execute(
            select(t).where(t.c.dataset_id == d).order_by(*t.primary_key.columns)).mappings()]
                for t in tables}


def index(records, key="id"):
    result = {r[key]: r for r in records}
    assert len(result) == len(records)
    return result


def group(records, key):
    result = defaultdict(list)
    for r in records:
        result[r[key]].append(r)
    return result


def same_scope(*records):
    assert len({(r["dataset_id"], r["service_id"]) for r in records}) == 1


def metric_value(row):
    # Independently reconstruct value from typed raw storage, not detector
    # evaluation objects or the published explanation.
    if row["representation"] in ("gauge", "reported_point"):
        return row["scalar_value"]
    if row["representation"] == "count_ratio":
        return 100 * row["numerator_count"] / row["denominator_count"]
    assert row["representation"] == "sample_mean"
    return row["total_value"] / row["sample_count"]


def audit(db, d, result):
    raw = rows(db, d, RAW)
    out = rows(db, d, DERIVED)
    registry = rows(db, d, (s.services, s.metric_streams, s.metric_definitions, s.telemetry_sources))
    services = index(registry["services"])
    streams = index(registry["metric_streams"])
    definitions = index(registry["metric_definitions"])
    events = index(raw["telemetry_events"])
    metrics = index(raw["metric_observations"], "event_id")
    batches = index(raw["import_batches"])
    kinds = {k: index(raw[t], "event_id") for k, t in
             (("metric", "metric_observations"), ("log", "log_events"),
              ("deployment", "deployments"), ("operational", "operational_events"))}
    assert set(events) == set().union(*(set(x) for x in kinds.values()))
    assert sum(map(len, kinds.values())) == len(events)
    assert sum(b["accepted_count"] for b in batches.values()) == len(events)
    for e in events.values():
        b = batches[e["first_batch_id"]]
        assert b["status"] == "accepted" and b["source_id"] == e["source_id"]
        same_scope(e, kinds[e["kind"]][e["id"]])
        assert e["service_id"] in services and 0 < e["input_revision"] <= result.row["input_revision"]
        assert e["event_at"] >= result.row["range_from"] and e["event_at"] < result.row["range_to"]
        assert e["ingested_at"] >= b["received_at"] and len(e["content_digest"]) == 64
    runs = index(out["analysis_runs"])
    assert len(runs) == 1 and runs[result.row["id"]] == result.row
    summary = result.row["result_summary"]
    assert summary["raw_events"] == len(events) and summary["metric_observations"] == len(metrics)
    assert result.row["status"] == "succeeded" and result.row["error_summary"] is None
    signals = index(out["detected_signals"])
    signal_links = group(out["signal_evidence"], "signal_id")
    assert set(signal_links) == set(signals)
    for ident, sig in signals.items():
        anchor = events[sig["anchor_event_id"]]
        same_scope(sig, anchor)
        assert sig["event_at"] == anchor["event_at"] and sig["first_run_id"] == result.row["id"]
        assert result.row["started_at"] <= sig["detected_at"] <= result.row["finished_at"]
        assert sig["explanation"] and len(sig["signal_fingerprint"]) == 64
        links = signal_links[ident]
        assert [l["event_id"] for l in links if l["role"] == "anchor"] == [anchor["id"]]
        for l in links:
            e = events[l["event_id"]]
            same_scope(sig, l, e)
            assert l["reason"]
            if l["role"] in ("baseline", "support") and anchor["kind"] == "metric":
                assert e["kind"] == "metric" and e["event_at"] < anchor["event_at"]
                assert metrics[e["id"]]["metric_stream_id"] == metrics[anchor["id"]]["metric_stream_id"]
        if anchor["kind"] == "metric":
            obs = metrics[anchor["id"]]
            stream = streams[obs["metric_stream_id"]]
            assert stream["metric_definition_id"] == sig["metric_definition_id"]
            assert sig["observed_value"] == pytest.approx(metric_value(obs))
            assert math.isfinite(sig["observed_value"])
        else:
            assert anchor["kind"] == "log" and sig["metric_definition_id"] is None

    incidents = index(out["incidents"])
    revisions = index(out["incident_revisions"])
    evidence = index(out["incident_evidence"])
    hypotheses = index(out["cause_hypotheses"])
    actions = index(out["recommendations"])
    ev_by_rev = group(evidence.values(), "incident_revision_id")
    h_by_rev = group(hypotheses.values(), "incident_revision_id")
    a_by_rev = group(actions.values(), "incident_revision_id")
    h_links = group(out["hypothesis_evidence"], "hypothesis_id")
    a_links = group(out["recommendation_evidence"], "recommendation_id")
    assert set(h_links) == set(hypotheses) and set(a_links) == set(actions)
    for e in evidence.values():
        target = signals[e["signal_id"]] if e["signal_id"] is not None else events[e["event_id"]]
        assert (e["event_id"] is None) != (e["signal_id"] is None)
        same_scope(e, target, revisions[e["incident_revision_id"]])
        assert e["explanation"]
    for h in hypotheses.values():
        assert h["summary"] and h["explanation"] and h["limitations"]
        assert h["evidence_strength"] in ("strong", "moderate", "weak")
        assert any(l["role"] == "supports" for l in h_links[h["id"]])
        for l in h_links[h["id"]]:
            e = evidence[l["incident_evidence_id"]]
            same_scope(h, l, e)
            assert h["incident_revision_id"] == l["incident_revision_id"] == e["incident_revision_id"]
            assert l["rationale"]
    for a in actions.values():
        assert a["advice"] and a["rationale"] and a["title"]
        if a["hypothesis_id"] is not None:
            h = hypotheses[a["hypothesis_id"]]
            same_scope(a, h)
            assert h["incident_revision_id"] == a["incident_revision_id"]
        for l in a_links[a["id"]]:
            e = evidence[l["incident_evidence_id"]]
            same_scope(a, l, e)
            assert a["incident_revision_id"] == l["incident_revision_id"] == e["incident_revision_id"]
            assert l["rationale"]

    assert len(incidents) == len(revisions) == len(out["lifecycle_events"]) == summary["incidents_created"]
    assert summary["qualifying_candidates"] == len(incidents)
    case_rows = []
    claimed_signals = set()
    for r in revisions.values():
        i = incidents[r["incident_id"]]
        life, = [l for l in out["lifecycle_events"] if l["incident_id"] == i["id"]]
        same_scope(r, i, life)
        assert r["revision_no"] == i["lifecycle_version"] == life["sequence_no"] == 1
        assert life["action"] == "opened" and i["status"] == life["to_status"] == "open"
        assert r["id"] == life["observed_revision_id"] and r["analysis_run_id"] == result.row["id"]
        assert r["first_detected_at"] == r["generated_at"] == i["opened_at"] == life["occurred_at"]
        assert r["qualification_state"] == "qualified" and r["started_at"] <= r["last_evidence_at"]
        members = ev_by_rev[r["id"]]
        symptom = [signals[e["signal_id"]] for e in members if e["relationship"] == "symptom"]
        assert symptom and r["started_at"] == min(x["event_at"] for x in symptom)
        for e in members:
            if e["signal_id"] is not None:
                assert e["signal_id"] not in claimed_signals
                claimed_signals.add(e["signal_id"])
        hs = sorted(h_by_rev[r["id"]], key=lambda x: x["rank"])
        acts = sorted(a_by_rev[r["id"]], key=lambda x: x["priority"])
        assert [h["rank"] for h in hs] == list(range(1, len(hs)+1))
        assert 1 <= len(acts) <= 6 and [a["priority"] for a in acts] == list(range(1, len(acts)+1))
        assert (r["investigation_state"] == "supported") == bool(hs)
        if not hs:
            assert r["limitations"] and all(a["hypothesis_id"] is None for a in acts)
        case_rows.append((services[i["service_id"]]["service_key"], r, hs, acts, members))
    with db.transaction() as session:
        assert session.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
        assert session.execute(text("PRAGMA foreign_key_check")).all() == []
        assert session.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001_foundation"

    # Actual persisted IDs, evidence counts and anchor values for the report.
    print("G35_AUDIT", json.dumps({"dataset_id": d, "run_id": result.row["id"],
        "summary": {k: val for k, val in summary.items() if k != "publication_guard"},
        "counts": {k: len(val) for k, val in (raw | out).items()},
        "cases": [{"service": name, "incident_id": r["incident_id"], "revision_id": r["id"],
                   "severity": r["severity"], "title": r["title"], "state": r["investigation_state"],
                   "limitations": r["limitations"],
                   "hypotheses": [{"id": h["id"], "key": h["rule_key"], "strength": h["evidence_strength"],
                       "limitations": h["limitations"], "links": dict(Counter(l["role"] for l in h_links[h["id"]])),
                       "supports": [{"evidence_id": l["incident_evidence_id"],
                           "signal_id": evidence[l["incident_evidence_id"]]["signal_id"],
                           "event_id": (signals[evidence[l["incident_evidence_id"]]["signal_id"]]["anchor_event_id"]
                               if evidence[l["incident_evidence_id"]]["signal_id"] is not None
                               else evidence[l["incident_evidence_id"]]["event_id"])}
                           for l in h_links[h["id"]] if l["role"] == "supports"]}
                       for h in hs],
                   "actions": [{"id": a["id"], "key": a["recommendation_key"],
                                "links": len(a_links[a["id"]])} for a in acts],
                   "evidence": dict(Counter(e["relationship"] for e in members))}
                  for name, r, hs, acts, members in case_rows]}, sort_keys=True, default=str))
    return case_rows, out, raw, definitions


def ingest_without_pool_code(db, catalog):
    d = catalog.create_dataset({"dataset_key": "g35-no-pool-code", "name": "Code removal variant"}).row["id"]
    choose(catalog, d, 1)
    source = catalog.register_source(d, {"source_key": scenario.SOURCE_KEY, "name": "Counterfactual raw import"}).row["id"]
    definitions = {r["metric_key"]: r["id"] for r in rows(db, d, (s.metric_definitions,))["metric_definitions"]}
    for key, display in scenario.SERVICES:
        service = catalog.register_service(d, {"service_key": key, "display_name": display}).row["id"]
        for metric, rep in scenario.streams(key):
            catalog.register_stream(d, stream_body(service, definitions[metric], source, rep))
    removed = 0
    for batch in scenario.iter_batches(d, 42):
        body = json.loads(batch)
        for r in body["records"]:
            if r["kind"] == "log" and r["data"].get("error_code") == "DB_POOL_EXHAUSTED":
                del r["data"]["error_code"]
                removed += 1
        response = Ingestion(db).ingest_json(v.canonical_json(body), dataset_id=d)
        assert response.status == "accepted" and response.accepted_count == len(body["records"])
        assert not response.duplicate_count and not response.rejected_count
    assert removed == 3
    return d


def test_canonical_and_independently_accepted_code_removed(db):
    c = Catalog(db)
    demo = Demo(db).create({"dataset_key": "g35-canonical", "scenario": scenario.SCENARIO, "seed": 42})
    d = demo.dataset_id
    choose(c, d)
    raw_before = rows(db, d, RAW)
    assert not any(rows(db, d, DERIVED).values())
    result = run(db, d)
    cases, derived, raw, definitions = audit(db, d, result)
    assert raw == raw_before
    by = {x[0]: x[1:] for x in cases}
    assert set(by) == {"order-service", "web-service", "payment-service"}
    order, hs, acts, members = by["order-service"]
    h, = hs
    assert (order["severity"], h["rule_key"], h["evidence_strength"]) == ("critical", "H_DB_POOL", "strong")
    assert by["web-service"][0]["severity"] == "medium" and not by["web-service"][1]
    assert by["payment-service"][0]["severity"] == "low" and not by["payment-service"][1]
    links = [l for l in derived["hypothesis_evidence"] if l["hypothesis_id"] == h["id"]]
    e_index = index(derived["incident_evidence"])
    sigs = index(derived["detected_signals"])
    logs = index(raw["log_events"], "event_id")
    support_sigs = [sigs[e_index[l["incident_evidence_id"]]["signal_id"]] for l in links
                    if l["role"] == "supports" and e_index[l["incident_evidence_id"]]["signal_id"] is not None]
    assert any(logs.get(x["anchor_event_id"], {}).get("error_code") == "DB_POOL_EXHAUSTED" for x in support_sigs)
    support = {definitions[x["metric_definition_id"]]["metric_key"]: x for x in support_sigs if x["metric_definition_id"]}
    assert {"db_connections", "error_rate", "response_time"} <= set(support)
    for key, value in (("db_connections", 100), ("error_rate", 35), ("response_time", 4500)):
        assert support[key]["observed_value"] == value
    deploy, = raw["deployments"]
    context, = [e for e in members if e["event_id"] == deploy["event_id"]]
    assert deploy["version"] == "v2.8.0" and context["relationship"] == "candidate_change"
    assert not any(l["incident_evidence_id"] == context["id"] and l["role"] == "supports" for l in links)
    print("G35_CANONICAL_SUPPORT", [(key, x["id"], x["anchor_event_id"], x["observed_value"], x["baseline_value"])
                                      for key, x in sorted(support.items())], "deployment", deploy["event_id"])
    assert run(db, d).replayed and rows(db, d, DERIVED) == derived and rows(db, d, RAW) == raw_before

    alt = ingest_without_pool_code(db, c)
    raw_alt = rows(db, alt, RAW)
    assert not any(rows(db, alt, DERIVED).values())
    # Digests are intentionally scope-bound. Compare accepted typed payloads
    # independently by stable external keys and registry semantics instead.
    def payloads(raw, d):
        registry = rows(db, d, (s.services, s.metric_streams, s.metric_definitions, s.telemetry_sources))
        service_keys = {r["id"]: r["service_key"] for r in registry["services"]}
        source_keys = {r["id"]: r["source_key"] for r in registry["telemetry_sources"]}
        defs = {r["id"]: r["metric_key"] for r in registry["metric_definitions"]}
        stream_keys = {r["id"]: (defs[r["metric_definition_id"]], r["representation"])
                       for r in registry["metric_streams"]}
        ev = index(raw["telemetry_events"])
        contents = {}
        for table in ("metric_observations", "log_events", "deployments", "operational_events"):
            for row in raw[table]:
                e = ev[row["event_id"]]
                value = {k: val for k, val in row.items()
                         if k not in ("event_id", "dataset_id", "service_id", "source_id", "metric_stream_id")}
                if table == "metric_observations":
                    value["stream"] = stream_keys[row["metric_stream_id"]]
                contents[e["external_event_key"]] = (e["kind"], e["event_at"],
                    service_keys[e["service_id"]], source_keys[e["source_id"]], value)
        return contents
    original = payloads(raw_before, d)
    changed = payloads(raw_alt, alt)
    assert set(original) == set(changed)
    diffs = [key for key in original if original[key] != changed[key]]
    assert len(diffs) == 3 and all("-order-pool-" in key for key in diffs)
    for key in diffs:
        a, b = original[key], changed[key]
        assert a[:4] == b[:4] and a[4]["error_code"] == "DB_POOL_EXHAUSTED"
        assert b[4] == (a[4] | {"error_code": None})
    alt_result = run(db, alt)
    a_cases, a_derived, a_raw, _ = audit(db, alt, alt_result)
    ab = {x[0]: x[1:] for x in a_cases}
    assert set(ab) == set(by)
    r, hs, acts, _ = ab["order-service"]
    assert r["severity"] == "critical" and r["investigation_state"] == "insufficient_evidence" and not hs
    assert [a["recommendation_key"] for a in acts] == [
        "verify_observed_symptom", "collect_pool_diagnostics", "review_preceding_change"]
    for name in ("web-service", "payment-service"):
        assert ab[name][0]["severity"] == by[name][0]["severity"]
        assert [a["recommendation_key"] for a in ab[name][2]] == [a["recommendation_key"] for a in by[name][2]]
    assert run(db, alt).replayed and rows(db, alt, DERIVED) == a_derived
    assert a_raw == raw_alt == rows(db, alt, RAW)
    assert rows(db, d, DERIVED) == derived and rows(db, d, RAW) == raw_before


@pytest.mark.parametrize("opposite", [False, True])
def test_accepted_pool_conflict_changes_strength_not_severity(db, setup, opposite):
    _, d, *_ = setup
    records = [record(f"db-{t+10}", "metric", t, {"metric_key": "db_connections",
               "representation": "gauge", "scalar_value": 20 if t < 0 else 100}) for t in range(-10, 2)]
    records += [ratio(0), ratio(1), fault(0, target="orders-db")]
    if opposite:
        records.append(record("opposite", "log", 0, {"level": "info", "message": "Opposite source report",
                       "error_code": "DB_POOL_AVAILABLE", "context": {"dependency": "orders-db"}}))
    push(db, d, records, "g35-conflict")
    r = run(db, d)
    cases, out, raw, _ = audit(db, d, r)
    (_, revision, hypotheses, actions, _), = cases
    h, = hypotheses
    assert revision["severity"] == "critical" and h["rule_key"] == "H_DB_POOL"
    assert h["evidence_strength"] == ("moderate" if opposite else "strong")
    conflict = [l for l in out["hypothesis_evidence"] if l["role"] == "conflicts"]
    assert len(conflict) == int(opposite)
    if opposite:
        e = index(out["incident_evidence"])[conflict[0]["incident_evidence_id"]]
        assert e["relationship"] == "conflicting"
        assert index(raw["log_events"], "event_id")[e["event_id"]]["error_code"] == "DB_POOL_AVAILABLE"
        assert any(a["recommendation_key"] == "review_conflicting_reports" for a in actions)
    assert run(db, d).replayed and rows(db, d, DERIVED) == out


def test_accepted_competing_cores_keep_shared_request_evidence_unassigned(db, setup):
    _, d, *_ = setup
    records = [fault(t, target="db") for t in (0, 2, 3)]
    records += [fault(t, code="UPSTREAM_TIMEOUT", target="upstream") for t in (1, 2, 3)]
    records += [ratio(0), ratio(1)]
    push(db, d, records, "g35-competing")
    result = run(db, d)
    cases, out, raw, _ = audit(db, d, result)
    assert len(cases) == 2
    assert result.row["result_summary"]["ambiguous_associations"] == 2
    assert result.row["result_summary"]["unassigned_signals"] == 2
    assert {r["severity"] for _, r, _, _, _ in cases} == {"medium"}
    assert len({r["incident_id"] for _, r, _, _, _ in cases}) == 2
    logs = index(raw["log_events"], "event_id")
    sig = index(out["detected_signals"])
    classified = []
    for _, r, hs, _, members in cases:
        codes = {logs[sig[e["signal_id"]]["anchor_event_id"]]["error_code"] for e in members
                 if e["signal_id"] is not None and e["relationship"] == "symptom"}
        classified.append(codes)
        assert all(h["evidence_strength"] == "weak" for h in hs)
    assert {frozenset(x) for x in classified} == {frozenset(["DB_POOL_EXHAUSTED"]), frozenset(["UPSTREAM_TIMEOUT"])}
    assert run(db, d).replayed and rows(db, d, DERIVED) == out
