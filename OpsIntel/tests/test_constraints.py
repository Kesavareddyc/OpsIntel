from datetime import timedelta
from sqlalchemy import select, update, delete, text, func
from sqlalchemy.exc import IntegrityError, StatementError
import pytest

from app.persistence import schema as s
from app.persistence.invariants import audit_telemetry, audit_run_scope, PersistenceInvariantError
from app.persistence.repositories import scoped_get, revision_for_incident, NotFoundInScope
from conftest import NOW, EARLIER, add, graph


@pytest.fixture
def two(db):
    with db.transaction(write=True) as session:
        a, b = graph(session, "a"), graph(session, "b")
        audit_telemetry(session)
        audit_run_scope(session)
    return a, b


def row(session, table, pk):
    return dict(session.execute(select(table).where(list(table.primary_key.columns)[0]==pk)).mappings().one())


def copy_row(session, table, pk, **changes):
    values = row(session, table, pk)
    for col in table.primary_key.columns:
        del values[col.name]
    values.update(changes)
    return add(session, table, **values)


def test_dataset_isolation_and_scoped_identity(db, two):
    a, b = two
    with db.transaction() as session:
        assert scoped_get(session, s.services, dataset_id=a["dataset"], row_id=a["service"])["service_key"] == "order"
        assert scoped_get(session, s.services, dataset_id=b["dataset"], row_id=b["service"])["service_key"] == "order"
        with pytest.raises(NotFoundInScope):
            scoped_get(session, s.services, dataset_id=a["dataset"], row_id=b["service"])
        with pytest.raises(NotFoundInScope):
            scoped_get(session, s.incidents, dataset_id=a["dataset"], service_id=b["service"], row_id=a["incident"])
        assert revision_for_incident(session, dataset_id=a["dataset"], service_id=a["service"],
                                     incident_id=a["incident"], revision_id=a["revision"])["id"] == a["revision"]
        with pytest.raises(NotFoundInScope):
            revision_for_incident(session, dataset_id=a["dataset"], service_id=a["service"],
                                  incident_id=b["incident"], revision_id=a["revision"])


# Every mutation targets an existing legitimate A row and attempts a B reference.
# The dataset column itself is never changed to make the attack consistent.
CROSS_DATASET = [
    ("metric_streams", "stream", "source_id", "source"),
    ("metric_streams", "stream", "metric_definition_id", "metric"),
    ("import_batches", "batch", "source_id", "source"),
    ("telemetry_events", "event.metric", "service_id", "service"),
    ("telemetry_events", "event.metric", "source_id", "source"),
    ("telemetry_events", "event.metric", "first_batch_id", "batch"),
    ("metric_observations", "event.metric", "metric_stream_id", "stream"),
    ("log_events", "event.log", "service_id", "service"),
    ("deployments", "event.deployment", "service_id", "service"),
    ("operational_events", "event.operational", "service_id", "service"),
    ("analysis_runs", "run", "service_id", "service"),
    ("detected_signals", "signal", "first_run_id", "run"),
    ("detected_signals", "signal", "anchor_event_id", "event.metric"),
    ("detected_signals", "signal", "metric_definition_id", "metric"),
    ("signal_evidence", "signal_evidence", "signal_id", "signal"),
    ("signal_evidence", "signal_evidence", "event_id", "event.metric"),
    ("incidents", "incident", "service_id", "service"),
    ("incident_revisions", "revision", "incident_id", "incident"),
    ("incident_revisions", "revision", "analysis_run_id", "run"),
    ("incident_evidence", "evidence", "incident_revision_id", "revision"),
    ("incident_evidence", "evidence", "signal_id", "signal"),
    ("cause_hypotheses", "hypothesis", "incident_revision_id", "revision"),
    ("hypothesis_evidence", "hypothesis_evidence", "hypothesis_id", "hypothesis"),
    ("hypothesis_evidence", "hypothesis_evidence", "incident_evidence_id", "evidence"),
    ("recommendations", "recommendation", "incident_revision_id", "revision"),
    ("recommendations", "recommendation", "hypothesis_id", "hypothesis"),
    ("recommendation_evidence", "recommendation_evidence", "recommendation_id", "recommendation"),
    ("recommendation_evidence", "recommendation_evidence", "incident_evidence_id", "evidence"),
    ("lifecycle_events", "lifecycle", "incident_id", "incident"),
    ("lifecycle_events", "lifecycle", "observed_revision_id", "revision"),
]


def get(graph, key):
    left, *right = key.split(".")
    return graph[left][right[0]] if right else graph[left]


@pytest.mark.parametrize("table_name,a_key,col,b_key", CROSS_DATASET)
def test_cross_dataset_fk_rejects(db, two, table_name, a_key, col, b_key):
    a,b = two
    table = s.metadata.tables[table_name]
    foreign_id = get(b,b_key)
    # For these five links create a wrong-scope, unoccupied parent so a
    # UNIQUE collision cannot mask the foreign-key assertion.
    with db.transaction(write=True) as session:
        if (table_name,col)==("metric_observations","metric_stream_id"):
            metric = copy_row(session,s.metric_definitions,b["metric"],metric_key="unused")
            foreign_id = copy_row(session,s.metric_streams,b["stream"],metric_definition_id=metric)
        elif (table_name,col) in (("incident_revisions","incident_id"),("lifecycle_events","incident_id")):
            foreign_id = copy_row(session,s.incidents,b["incident"],episode_key="unused")
        elif (table_name,col) in (("cause_hypotheses","incident_revision_id"),("recommendations","incident_revision_id")):
            foreign_id = copy_row(session,s.incident_revisions,b["revision"],revision_no=2)
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        with db.transaction(write=True) as session:
            session.execute(update(table).where(list(table.primary_key.columns)[0]==get(a,a_key)).values({col:foreign_id}))


def test_cross_service_and_revision_guards(db, two):
    a, _ = two
    with db.transaction(write=True) as session:
        sibling = add(session, s.services, dataset_id=a["dataset"], service_key="other", display_name="Other", created_at=NOW)
        other_event = copy_row(session, s.telemetry_events, a["event"]["log"], service_id=sibling, external_event_key="other-log")
        add(session, s.log_events, dataset_id=a["dataset"], service_id=sibling, event_id=other_event,
            event_kind="log", level="error", message="other")
        other_incident = copy_row(session, s.incidents, a["incident"], episode_key="other")
        other_rev = copy_row(session, s.incident_revisions, a["revision"], incident_id=other_incident)
        next_rev = copy_row(session, s.incident_revisions, a["revision"], revision_no=2)
        other_evidence = copy_row(session, s.incident_evidence, a["evidence"], incident_revision_id=next_rev)
        other_hypothesis = copy_row(session, s.cause_hypotheses, a["hypothesis"], incident_revision_id=next_rev)
    for table, key, value in (
        (s.signal_evidence, a["signal_evidence"], {"event_id":other_event}),
        (s.incident_evidence, a["evidence"], {"event_id":other_event, "signal_id":None}),
        (s.lifecycle_events, a["lifecycle"], {"observed_revision_id":other_rev}),
        (s.hypothesis_evidence, a["hypothesis_evidence"], {"incident_evidence_id":other_evidence}),
        (s.hypothesis_evidence, a["hypothesis_evidence"], {"hypothesis_id":other_hypothesis}),
        (s.recommendations, a["recommendation"], {"hypothesis_id":other_hypothesis}),
        (s.recommendation_evidence, a["recommendation_evidence"], {"incident_evidence_id":other_evidence}),
    ):
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            with db.transaction(write=True) as session:
                session.execute(update(table).where(table.c.id==key).values(**value))
    with db.transaction() as session:
        assert revision_for_incident(session, dataset_id=a["dataset"], service_id=a["service"],
                                     incident_id=a["incident"], revision_id=next_rev)["revision_no"] == 2
        with pytest.raises(NotFoundInScope):
            revision_for_incident(session, dataset_id=a["dataset"], service_id=a["service"],
                                  incident_id=a["incident"], revision_id=other_rev)


@pytest.mark.parametrize("kind,table", [("metric",s.metric_observations),("log",s.log_events),
                                       ("deployment",s.deployments),("operational",s.operational_events)])
def test_matching_typed_payload_and_audit(db, two, kind, table):
    a,_ = two
    with pytest.raises(IntegrityError):
        with db.transaction(write=True) as session:
            session.execute(update(table).where(table.c.event_id==a["event"][kind]).values(event_kind="invalid"))
    # A parent without its required payload can exist momentarily; the
    # transaction boundary must audit before accepting it.
    with pytest.raises(PersistenceInvariantError, match="missing matching"):
        with db.transaction(write=True) as session:
            session.execute(delete(table).where(table.c.event_id==a["event"][kind]))
            audit_telemetry(session)
    with db.transaction() as session:
        audit_telemetry(session)


def test_same_kind_event_source_timestamp_scopes(db,two):
    a,_=two
    for values in ({"observed_at":EARLIER-timedelta(seconds=1)}, {"representation":"reported_point"},):
        with pytest.raises(IntegrityError):
            with db.transaction(write=True) as session:
                session.execute(update(s.metric_observations).where(s.metric_observations.c.event_id==a["event"]["metric"]).values(**values))
    with pytest.raises(IntegrityError,match="FOREIGN KEY"):
        with db.transaction(write=True) as session:
            add(session,s.log_events,dataset_id=a["dataset"],service_id=a["service"],event_id=a["event"]["metric"],
                event_kind="log",level="error",message="must not attach to a metric")


def test_nullable_run_service_audit(db,two):
    a,_=two
    with pytest.raises(PersistenceInvariantError,match="outside run"):
        with db.transaction(write=True) as session:
            other = add(session,s.services,dataset_id=a["dataset"],service_key="other",display_name="Other",created_at=NOW)
            session.execute(update(s.analysis_runs).where(s.analysis_runs.c.id==a["run"]).values(service_id=other))
            audit_run_scope(session)
    with db.transaction(write=True) as session:
        session.execute(update(s.analysis_runs).where(s.analysis_runs.c.id==a["run"]).values(service_id=None))
        audit_run_scope(session)


@pytest.mark.parametrize("name,key", [
    ("datasets","dataset"),("telemetry_sources","source"),("services","service"),("metric_definitions","metric"),
    ("metric_streams","stream"),("import_batches","batch"),("telemetry_events","event.metric"),
    ("analysis_runs","run"),("detected_signals","signal"),("signal_evidence","signal_evidence"),
    ("incidents","incident"),("incident_revisions","revision"),("incident_evidence","evidence"),
    ("cause_hypotheses","hypothesis"),("hypothesis_evidence","hypothesis_evidence"),
    ("recommendations","recommendation"),("recommendation_evidence","recommendation_evidence"),
    ("lifecycle_events","lifecycle")
])
def test_scoped_uniques(db,two,name,key):
    a,_=two
    with pytest.raises(IntegrityError, match="UNIQUE"):
        with db.transaction(write=True) as session:
            copy_row(session,s.metadata.tables[name],get(a,key))


@pytest.mark.parametrize("table,key,values", [
    (s.datasets,"dataset",{"input_revision":-1}), (s.datasets,"dataset",{"kind":"demo"}),
    (s.analysis_runs,"run",{"range_to":EARLIER}), (s.analysis_runs,"run",{"attempt_no":0}),
    (s.metric_observations,"event.metric",{"scalar_value":None}),
    (s.metric_observations,"event.metric",{"sample_count":1}),
    (s.metric_observations,"event.metric",{"window_start":EARLIER}),
    (s.import_batches,"batch",{"accepted_count":-1}),
    (s.incidents,"incident",{"status":"acknowledged"}),
    (s.incidents,"incident",{"status":"resolved"}),
    (s.incidents,"incident",{"lifecycle_version":0}),
    (s.incident_revisions,"revision",{"qualification_state":"unknown"}),
    (s.incident_revisions,"revision",{"qualification_state":None}),
    (s.incident_revisions,"revision",{"qualification_state":"no_longer_qualifies"}),
    (s.incident_revisions,"revision",{"revision_no":0}),
    (s.incident_evidence,"evidence",{"signal_id":None}),
    (s.cause_hypotheses,"hypothesis",{"rank":0}),
    (s.recommendations,"recommendation",{"priority":0}),
    (s.lifecycle_events,"lifecycle",{"observed_revision_id":None}),
    (s.lifecycle_events,"lifecycle",{"action":"resolved","from_status":"open","to_status":"resolved",
                                     "command_key":"cmd","sequence_no":2,"note":" "}),
    (s.lifecycle_events,"lifecycle",{"action":"started","from_status":"resolved","to_status":"in_progress",
                                     "command_key":"cmd","sequence_no":2}),
])
def test_checks_and_not_null(db,two,table,key,values):
    a,_=two
    with pytest.raises(IntegrityError):
        with db.transaction(write=True) as session:
            session.execute(update(table).where(list(table.primary_key.columns)[0]==get(a,key)).values(**values))


def test_metric_shapes_and_zero_count_semantics(db,two):
    a,_=two
    with db.transaction(write=True) as session:
        # Use independent canonical streams/events for each representation.
        common=dict(dataset_id=a["dataset"],service_id=a["service"])
        defs=[("ratio","count_ratio","percent","count_ratio"),("mean","mean_duration","ms","sample_mean"),
              ("reported","mean_duration","ms","reported_point")]
        obs={}
        for key,semantic,unit,rep in defs:
            md=add(session,s.metric_definitions,dataset_id=a["dataset"],metric_key=key,display_name=key,
                   semantic_kind=semantic,unit=unit,definition_version=1)
            stream=add(session,s.metric_streams,**common,metric_definition_id=md,source_id=a["source"],representation=rep)
            eid=copy_row(session,s.telemetry_events,a["event"]["metric"],external_event_key=key)
            shape={"window_start":EARLIER-timedelta(minutes=1)}
            shape.update({"numerator_count":0,"denominator_count":0} if key=="ratio" else {"total_value":0,"sample_count":0})
            if key=="reported": shape={"scalar_value":80}
            add(session,s.metric_observations,**common,source_id=a["source"],event_id=eid,event_kind="metric",
                observed_at=EARLIER,metric_stream_id=stream,representation=rep,**shape)
            obs[key]=eid
        audit_telemetry(session)
    for key,changes in (("ratio",{"numerator_count":1}),("ratio",{"denominator_count":-1}),
                        ("ratio",{"window_start":EARLIER}),("ratio",{"scalar_value":1}),
                        ("mean",{"total_value":1}),("mean",{"sample_count":-1}),
                        ("reported",{"sample_count":1})):
        with pytest.raises(IntegrityError):
            with db.transaction(write=True) as session:
                session.execute(update(s.metric_observations).where(s.metric_observations.c.event_id==obs[key]).values(**changes))
    with db.transaction() as session:
        result=row(session,s.metric_observations,obs["ratio"])
        assert result["denominator_count"]==0 and result["scalar_value"] is None
        assert row(session,s.metric_observations,obs["mean"])["sample_count"]==0


def test_exact_count_and_finite_binding(db,two):
    a,_=two
    for table,key,col,bad in [
        (s.metric_observations,"event.metric","scalar_value",float("nan")),
        (s.metric_observations,"event.metric","scalar_value",float("inf")),
        (s.metric_observations,"event.metric","scalar_value",True),
        (s.import_batches,"batch","accepted_count",True),
        (s.import_batches,"batch","accepted_count",1.25),
        (s.import_batches,"batch","accepted_count",2**63),
        (s.services,"service","metadata",{"bad":float("nan")}),
        (s.services,"service","metadata",{"big":"x"*8192}),
        (s.services,"service","metadata",{"a":{"b":{"c":{"d":{"e":{"f":{"g":{"h":{"i":1}}}}}}}}}),
        (s.datasets,"dataset","created_at",NOW.replace(tzinfo=None)),
    ]:
        with pytest.raises(StatementError):
            with db.transaction(write=True) as session:
                session.execute(update(table).where(list(table.primary_key.columns)[0]==get(a,key)).values({col:bad}))
    with db.transaction(write=True) as session:
        session.execute(update(s.import_batches).where(s.import_batches.c.id==a["batch"]).values(duplicate_count=2**63-1))
    with db.transaction() as session:
        assert row(session,s.import_batches,a["batch"])["duplicate_count"]==2**63-1


def test_no_cascade_and_nonreused_all_generated_ids(db):
    with db.transaction(write=True) as session:
        a=graph(session)
    with pytest.raises(IntegrityError,match="FOREIGN KEY"):
        with db.transaction(write=True) as session:
            session.execute(delete(s.datasets).where(s.datasets.c.id==a["dataset"]))
    with db.transaction(write=True) as session:
        # Test-only dependency-ordered fixture cleanup; NOT a demo reset feature.
        before={t.name:session.scalar(select(func.max(t.c.id))) for t in s.metadata.tables.values()
                if "id" in t.c and t is not s.local_settings}
        assert len(before)==18
        for t in reversed(s.metadata.sorted_tables):
            if t is not s.local_settings:
                session.execute(delete(t))
        graph(session)
        after={t.name:session.scalar(select(func.max(t.c.id))) for t in s.metadata.tables.values()
               if "id" in t.c and t is not s.local_settings}
        assert all(after[k]>v for k,v in before.items())
        assert session.execute(text("PRAGMA foreign_key_check")).all()==[]
