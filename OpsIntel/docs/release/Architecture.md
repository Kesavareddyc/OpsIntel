# Architecture and data semantics

```text
Browser (Jinja2 + local CSS / JS / Chart.js)
    | fixed localhost HTTP, typed versioned API
FastAPI perimeter / contract validation / routes
    | explicit selected dataset and revision guards
Application use cases: Catalog -> normalization / ingestion
                            -> explicit analysis / publication
Domain: OIE-1 -> correlation / qualification -> hypotheses / advisory actions
    | immutable evidence links / lifecycle, query read models
SQLAlchemy Core transactions -> SQLite WAL / Alembic migration
    | dataset-scoped persisted raw facts, runs, signals, revisions, notes
Browser: dashboard / investigation / operational views / Settings
```

Core implementation: `app/domain/` pure validation, deterministic
normalization, math, detection, correlation, investigation, health and
analytics; `app/application/` scoped catalog, transaction orchestration,
publication and read models; `app/persistence/` schema, invariant and
database lifetime; `app/api/` strict local perimeter and `app/web/`
server-rendered views. App factory and only supported launcher are
`app/main.py` and `app/__main__.py`. Migration head 0001_foundation
(23 domain tables plus Alembic/SQLite metadata); explicit local path
`data/opsintel.sqlite3`. No automatic legacy import. Transactions enforce
foreign keys, exact scoped identity, all-or-nothing accepted/rejected
batches, revision CAS, exact replays, separate run/publication status and
recovery. Data is not sent to a cloud service.

## Recorded metric semantics

| Metric / unit | Representation | Correct calculation |
|---|---|---|
| cpu_usage / percent | gauge | timestamped measured 0–100 utilization; summaries of observed gauge points, not fabricated missing data |
| error_rate / percent | count_ratio | 100 × sum(failed terminal eligible attempts) / sum(eligible terminal attempts); terminal 2xx/3xx/4xx/5xx, failure or timeout; ordinary 4xx denominator only; exclude incomplete and non-request probes; zero denominator unavailable |
| response_time / ms | sample_mean | sum(elapsed measured terminal attempt milliseconds) / sum(measured duration samples); denominator is measured durations, not error attempts; zero count unavailable |
| db_connections / count | gauge | observed nonnegative integer used connections; capacity not inferred |

Unweighted reported_point values are not pooled as weighted ratios or
means. Canonical profiles are fixed; custom definitions preserve their
own unit/meaning, not invented thresholds. Time ranges are scoped
half-open [from,to); comparisons require actual eligible coverage,
not invented zeros. Gauges, ratio/count and mean math use representable
normalized inputs and preserve exact event identities. The UI exposes
coverage and unknown/partial states.

## OIE-1, intelligence and health

Detector uses at most 30 eligible previous observations in a six-hour
history window, minimum ten. Median baseline and median absolute
deviation (MAD); scaled MAD = 1.4826 × MAD. Score = (observed -
median)/scale where supported, with |score| ≥ 3.5 significant and ≥ 6
high plus profile-specific effect thresholds. Zero MAD or insufficient
history never creates invented z scores. Threshold flags and adjacent
confirmation, eligibility and data coverage are separate; see G1.3 and
`app/domain/detection/oie.py` for the full exact rules and constants.

Correlate by affected service, time, family/target/signature and exact
supporting witnesses. Context/changes cannot independently qualify
incidents. Reconciliation maintains meaningful scoped episodes, revisions,
unresolved cases, terminal resolved history and new recurrences. Six
structured cause rules rank supporting evidence and recognize conflicting
or insufficient evidence; weak/moderate/strong are evidentiary strength,
not probabilities. Prioritized actions (up to six) are advisory, never
executed. No trained model, LLM, root-cause guarantee or autonomous agent.

Recorded health is independent of case closure. Use common dataset
event-time anchor with a ten-minute window, eligibility, core stream
coverage and evidence of active/cleared adverse conditions. Healthy
requires fresh adjacent eligible normal core observations; explicit
confirmed request impact/unavailability can be unhealthy, resource or
unconfirmed/repeated error evidence degraded, missing/stale/unsupported
evidence unknown. Historical health is explicitly reconstructed at the
recorded time, not a measurement of the live infrastructure.

## Deterministic demo

`app/domain/demo/scenario.py`: operations_incident_v1, version 1, seed
42 default (0 to 2^31-1); SHA-256 deterministic variation, 2,880 minute
observations over the fixed 48-hour recorded scenario anchored
2026-01-15 12:00 UTC. Four services. Order is degraded in its final
period, has deployment candidates and structured pool logs; Web resource
pressure and unrelated Payment errors remain distinct. User is normal.
The accepted raw fixture count is 37,448; initial qualified incidents
are three. New dataset creation is isolated and explicit analysis is
separate. Exact IDs/timestamps of execution and inserted rows can differ
between fresh datasets. No wall clock or network determines generated
raw content.

## Security, limits and known limitations

One local operator and cooperating application processes; fixed IPv4
loopback 127.0.0.1:8000, no proxy forwarding, external requests or open
LAN listener. Strict Host/Origin/write token and request shape, same
origin assets, escaped text, CSP/no-store, scope/revision validation;
not multi-user auth or protection against another process with the same
local privileges. SQLite WAL and advisory lock prevent unintended
cooperating writer collision, not arbitrary OS file access. Keep the
database and backups private. No embedded credentials or user data.
Never expose this launcher to public internet or port forwarding.
No encryption-at-rest, production deployment, PostgreSQL test or
capacity/SLA / current-live monitoring claim. Local file permissions
and actual source data quality matter.

Request 2 MiB, payload 1 MiB and 5,000 records per import; analysis
20,000 observations per service, 50,000 per dataset, chart 5,000
points per stream. Bounds and stale selections fail explicitly, rather
than silently truncating or fabricating output. A small imported dataset
may lack eligible coverage; repeated resolution does not prove recovery.
A local-only Chart.js asset is distributed with the original license.
