# Operator Guide

## Ten functional screens

After selecting a dataset, `d` is its actual decimal dataset ID and `i`
is the incident ID. `/` redirects to the selected dashboard or shows
the unselected state. Use the sidebar and evidence links; do not guess IDs.

| Screen | Route | What you can do |
|---|---|---|
| Dashboard | /d/{d}/dashboard | Review four KPIs, focal incident, hypotheses, advice, evidence timeline, actual chart, active cases and recorded service health. Choose scope/range. |
| Incidents | /d/{d}/incidents | Filter by supported status, severity, service and text; follow the exact incident. |
| Incident details | /d/{d}/incidents/{i} | Review persisted revisions, hypothesis evidence and limits, correlated facts, advisory actions, notes and history. Acknowledge, start or resolve with note where allowed. |
| Events & Correlation | /d/{d}/events | Filter raw/correlated events, page through actual IDs and inspect revision-linked evidence. |
| Logs | /d/{d}/logs | Filter time, service, level and text; inspect escaped message and linked facts. |
| Metrics | /d/{d}/metrics | Select source/stream/definition, inspect units, observed points and recorded signals; charts, summaries, coverage and exact data. Register stream on imported dataset. |
| Deployments | /d/{d}/deployments | Filter timestamped recorded versions and outcomes; association is not causation. |
| Services | /d/{d}/services | Registered services, recorded health, evidence and recent events; register services on imported dataset. |
| Analytics | /d/{d}/analytics | Recorded-time metrics and investigation lifecycle cohorts, scope and data availability. |
| Settings | /settings | Create/select dataset, fresh synthetic demo, catalog, imports, run/history, guarded demo-only reset and limits. |

## Browser walkthrough (no curl or fabricated data)

Open the new empty workspace at the fixed local address.
Create fresh seed-42 demo, analyze explicitly, navigate to dashboard.
Confirm three active cases and four services. Times are UTC and recorded
time is distinct from detection/ingestion UTC. The canonical Order Service
degradation includes 95% CPU, 35% failed eligible attempts, 4,500 ms elapsed
mean and 100 observed connections at the impacted period. These are
specific observations, not the dashboard window aggregates. A preceding
deployment is only candidate change evidence. The structured pool-exhausted
logs support a strong database-pool hypothesis, not confirmed root cause.

Open the focal investigation, expand reasoning/advice, follow referenced
events, log, deployment and metric links; compare precise time/ID. Select
filters on each screen; change the event range and service scope, and
inspect unavailable states. Mark the case in progress using the real action,
then resolve with an operator note. Reopen history or analytics; health
can remain unhealthy after resolution because the recorded condition
persists. A stale tab must refresh before retrying a refused change.
Stop only the owned server and restart to confirm durable data. To delete
a disposable demo, read its key in Settings, type that exact key and check
the confirmation. This deletion is irreversible and does not delete
imported datasets. There is no automatic demo deletion.

### Import data

For a separate imported dataset use Settings:
1. Create a fresh key and name (example `sample-import` / Sample Import).
2. Select it in Active dataset and Apply. Inspect the dataset ID in the
   rendered JSON template. Do not assume it is 1.
3. Register source key `local-import`, name Local Import, and service key
   `order-service`, display name Order Service. Register canonical streams
   for this source and service: cpu_usage/gauge, error_rate/count_ratio,
   response_time/sample_mean. The imported dataset includes canonical
   definitions; do not recreate them. No custom profile is needed.
4. The file `examples/recorded-telemetry.json` uses placeholder ID `"1"`.
   Edit only a copy of its dataset_id to the actual selected ID. The
   registered source and service keys must match. Import typed JSON by paste
   or file using the Settings form. Use UTF-8 without BOM.
5. Import `examples/recorded-metrics.csv` as CSV, choose local-import;
   its distinct later slots avoid a metric-slot collision with the JSON
   sample. Expected on a fresh configured sample dataset: four JSON
   accepted facts and three CSV accepted facts. The small sample does not
   promise a statistically qualified incident or measured health.
6. Review import outcomes/history. **Import only** does not run analysis.
   **Import & analyze** requests explicit separate analysis after a
   committed import. Rejection is atomic. An explicitly retried identical
   key/content replays prior outcome; a key with altered content conflicts.
   A different key for identical facts counts duplicates. After a committed
   rejection, correct input and use a fresh key. For unknown transport
   outcome, refresh or retry identical data, not a fresh key.
7. Do not submit real sensitive logs to a shared demonstration. Data is
   persisted locally in the project's database.

JSON envelope keys: schema_version (integer 1), dataset_id (decimal string),
source_key, batch_key, records. Each record contains service_key,
external_event_key, kind, UTC-aware event_at and kind-specific data.
For exact count fields use decimal integer strings in JSON (never rounded
floating/exponent tokens); preserve exact timestamps and offsets. CSV is a
metric-only exact ordered header as supplied, blank unused columns are
null, and blank external event key gets deterministic scope/slot identity.
Use explicit offsets or Z; UI reports UTC. Request body max 2 MiB, import
payload max 1 MiB / 5,000 records. No arbitrary log file, archive, URL or
file-path import. Limits are checked on original bytes; no numeric
reserialization by browsers.

A failed analysis never undoes a committed import. Refresh authoritative
history and retry if the interface permits. Historical views are labeled,
and actions outside the active dataset are refused.
