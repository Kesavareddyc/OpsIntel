# Required features and screen evidence

Locked feature acceptance remains F01–F15, not a reduced release scope.
The following references are to already executed G1–G6 evidence (not a
claim of a second new browser run during G7). G6 B01–B04 verified the
actual browser journey and explicit lifecycle/ingestion/restart security.
The test suite remains in `tests/` and the approved plan in `docs/`.
The full private, frozen G6 archive contains all 88 screenshots and all
records; this release includes representative actual PNGs and the
synthetic G51–G56 fixtures required by frozen verification tests.

| ID | Acceptance retained | Screen / representative proof | Regression family |
|---|---|---|---|
| F01 | Register services and inspect scoped inventory/health/evidence | [Services](screenshot-proof/services-1920.png), Settings | catalog_g23, reads_g43, operational_g54 |
| F02 | Typed JSON/CSV, atomic rejection, exact replay and duplicate handling | [Settings](screenshot-proof/settings-1920.png) | normalization_g23, ingestion_g24, management_g55 |
| F03 | Baseline, deviations, severity, actual units and signals | [Metrics](screenshot-proof/metrics-1920.png) | detector_g31, detector_snapshot_g31, metric_math_g31 |
| F04 | Scoped correlation and defensible same-case evidence links | [Events](screenshot-proof/events-1920.png) | correlation_g32, correlation_snapshot_g32, investigation_g53 |
| F05 | Qualified separate incidents and immutable investigation revisions | [Incident details](screenshot-proof/detail-1920.png) | intelligence_gate_g35, publication_g34, investigation_g53 |
| F06 | Reasoned hypotheses, support/conflict/insufficient evidence | [Incident details](screenshot-proof/detail-1920.png) | hypotheses_actions_g33, investigation_snapshot_g33 |
| F07 | Prioritized advisory steps, no automated remediation | [Dashboard](screenshot-proof/dashboard-1920.png), details | hypotheses_actions_g33, dashboard_g52 |
| F08 | Acknowledge/start/resolve with note/history, stale command protection | [Incidents](screenshot-proof/incidents-1920.png), details | lifecycle_g41, publication_g34, investigation_g53 |
| F09 | Measured recorded health, unknown and resolution independence | [Services](screenshot-proof/services-1920.png) | health_g42, reads_g43, operational_g54 |
| F10 | Metric chart and weighted summaries with units/coverage and comparisons | [Metrics](screenshot-proof/metrics-1920.png), dashboard | metric_math_g31, reads_g43, dashboard_g52 |
| F11 | Scoped log filters and exact incident-evidence linkage | [Logs](screenshot-proof/logs-1920.png) | ingestion_g24, reads_g43, operational_g54 |
| F12 | Recorded deployment versions/time/outcomes, candidate change | [Deployments](screenshot-proof/deployments-1920.png) | correlation_g32, reads_g43, operational_g54 |
| F13 | Scope-aware actual lifecycle/cohort/trend analytics | [Analytics](screenshot-proof/analytics-1920.png) | reads_g43, operational_g54 |
| F14 | Isolated deterministic synthetic demo creation/analysis/reset | [Dashboard](screenshot-proof/dashboard-1920.png), Settings | demo_g24, intelligence_gate_g35, management_g55 |
| F15 | Functional catalog/selection/import/runs/reset/settings | [Settings](screenshot-proof/settings-1920.png) | catalog_g23, management_g55, shell_g51 |

## Accepted real screenshots (desktop and mobile)

Every image is the unmodified corresponding PNG from the accepted G6 actual
browser archive (SHA-256 `7c3f999edc64e3cf817a18045d064c433a1002fe07bb7824eec7c0699a974b00`).
They are recorded demonstration data, not a mock-up and not live infrastructure.

| Screen | 1920×1080 | 390×844 |
|---|---|---|
| Dashboard | [desktop](screenshot-proof/dashboard-1920.png) | [mobile](screenshot-proof/dashboard-390.png) |
| Incidents | [desktop](screenshot-proof/incidents-1920.png) | [mobile](screenshot-proof/incidents-390.png) |
| Incident details | [desktop](screenshot-proof/detail-1920.png) | [mobile](screenshot-proof/detail-390.png) |
| Events & Correlation | [desktop](screenshot-proof/events-1920.png) | [mobile](screenshot-proof/events-390.png) |
| Logs | [desktop](screenshot-proof/logs-1920.png) | [mobile](screenshot-proof/logs-390.png) |
| Metrics | [desktop](screenshot-proof/metrics-1920.png) | [mobile](screenshot-proof/metrics-390.png) |
| Deployments | [desktop](screenshot-proof/deployments-1920.png) | [mobile](screenshot-proof/deployments-390.png) |
| Services | [desktop](screenshot-proof/services-1920.png) | [mobile](screenshot-proof/services-390.png) |
| Analytics | [desktop](screenshot-proof/analytics-1920.png) | [mobile](screenshot-proof/analytics-390.png) |
| Settings | [desktop](screenshot-proof/settings-1920.png) | [mobile](screenshot-proof/settings-390.png) |

Full G6 proof included widths 390, 1024, 1672 and 1920, 78 layout records,
real native keyboard/skip-focus, semantics, chart/API identity, local
network and explicit write ledger. This is not a broad accessibility or
production security certification.
