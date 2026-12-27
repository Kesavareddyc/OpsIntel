# OpsIntel — AI-Powered Operations Intelligence Platform

A local-first operations investigation platform for detecting unusual operational behavior, correlating telemetry, investigating incidents, and recording human decisions. Built with deterministic statistical and rule-based intelligence, without a paid API, cloud dependency or an LLM.

**v1.0.0 · 15 mandatory features · 10 functional screens · 938 cumulative Python tests passed on Linux and Windows (approved G6 baseline).**

![Actual OpsIntel dashboard populated with recorded synthetic demo data](docs/release/screenshot-proof/dashboard-1920.png)

## Why OpsIntel?

Investigating a service failure requires examining metrics, logs, deployments and operational events together. OpsIntel turns these recorded facts into auditable signals, service-scoped incidents, evidence-linked cause hypotheses and advisory recommendations — while clearly distinguishing a hypothesis from a confirmed cause.

## Core capabilities

- Typed JSON and metrics CSV ingestion with atomic validation, exact replay and dataset isolation.
- Statistical and rule-based anomaly detection over recorded metrics and events.
- Evidence-based incident correlation, investigation revisions and advisory recommended actions.
- Incident acknowledgement, in-progress and resolution workflow with persisted history and stale-write protection.
- Recorded service health, metric trends, logs, deployment history and analytics.
- Deterministic synthetic demo, explicit analysis, dataset registration, imports and guarded demo reset.
- Responsive desktop/mobile interface with accessible navigation and local-only assets.

## Technology stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12, FastAPI, Uvicorn |
| Persistence | SQLite, SQLAlchemy Core, Alembic migrations |
| Frontend | Jinja2, HTML/CSS, vanilla JavaScript, Chart.js |
| Verification | pytest, HTTPX, JavaScript tests, real Chromium browser evidence |

## Architecture

```mermaid
flowchart TD
    UI["Browser · Jinja2 / Chart.js"] --> API["FastAPI · scoped REST API"]
    API --> USE["Application use cases"]
    USE --> ING["Telemetry ingestion & normalization"]
    USE --> OIE["Operations Intelligence Engine"]
    OIE --> COR["Correlation · hypotheses · recommendations"]
    USE --> LIFE["Investigation lifecycle & read models"]
    ING --> DB["SQLite · SQLAlchemy Core"]
    COR --> DB
    LIFE --> DB
```

## Run locally (Windows x64)

Recommended: use the approved **OpsIntel-v1.0.0-Release.zip** from the repository's Releases page once published. The release contains the exact offline wheels for Windows and Linux and a manifest; the Git source checkout intentionally excludes those wheels and the original release manifest. Do not extract over an existing installation or database.

Prerequisites: installed 64-bit CPython 3.12 with venv/ensurepip, plus Chrome or Edge for the UI. From the extracted release's `OpsIntel` folder in PowerShell:

```powershell
py -3.12 -m venv .venv
$py = Join-Path (Get-Location) '.venv\Scripts\python.exe'
& $py -m pip --isolated --disable-pip-version-check install --no-index --no-cache-dir --only-binary=:all: --require-hashes --find-links offline-wheels\windows -r requirements-windows.lock
& $py -m pip check
& $py -m app.persistence.migrate
& $py -m app
```

Open **http://127.0.0.1:8000/**. Stop only the server you started using Ctrl+C. The expected initial state is a blank workspace with unavailable KPIs until a dataset is selected.

### Linux x86-64

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --no-cache-dir --only-binary=:all: --require-hashes --find-links offline-wheels/linux -r requirements-linux.lock
.venv/bin/python -m pip check
.venv/bin/python -m app.persistence.migrate
.venv/bin/python -m app
```

For development from a Git checkout, copy the platform-specific `offline-wheels` directory from the separately obtained approved release into the checkout (ignored by Git) and use the same commands. The checked-in lockfiles also allow a hash-checked binary-only network installation if all pinned artifacts are available from the package index; this network path was not verified as part of delivery.

## Explore the demo

1. Open **Settings**.
2. Keep seed **42** and select **Create fresh demo & select**.
3. Select **Analyze** and wait for completion.
4. Open **Dashboard** and investigate the Order Service incident. Review linked observations, recorded deployment, cause hypotheses and advisory actions.
5. Explore all functional screens and try a human-managed incident lifecycle on the disposable demo.

The canonical fixture contains 37,448 recorded telemetry events and produces three qualified cases (Order, Web and Payment). This is reproducible synthetic data, not a live monitoring connection. For custom recorded data, see the [operator guide](docs/release/Operator%20Guide.md) and [sample JSON](examples/recorded-telemetry.json) / [CSV](examples/recorded-metrics.csv).

## Application screens

| | |
| --- | --- |
| [Incidents](docs/release/screenshot-proof/incidents-1920.png) | [Incident Details](docs/release/screenshot-proof/detail-1920.png) |
| [Events & Correlation](docs/release/screenshot-proof/events-1920.png) | [Logs](docs/release/screenshot-proof/logs-1920.png) |
| [Metrics](docs/release/screenshot-proof/metrics-1920.png) | [Deployments](docs/release/screenshot-proof/deployments-1920.png) |
| [Services](docs/release/screenshot-proof/services-1920.png) | [Analytics](docs/release/screenshot-proof/analytics-1920.png) |
| [Dashboard](docs/release/screenshot-proof/dashboard-1920.png) | [Settings](docs/release/screenshot-proof/settings-1920.png) |

[All desktop and mobile screenshots / feature traceability](docs/release/Traceability.md) are from actual accepted browser evidence, not UI mockups.

## Project structure

```text
app/
  api/            Versioned HTTP contracts and local protection
  application/    Use cases and read models
  domain/         Detection, correlation, hypotheses, lifecycle and health
  persistence/    SQLAlchemy schema, transactions, repositories and migrations
  static/         Local CSS, JavaScript and Chart.js
  templates/      Jinja2 views
  web/            UI adapters
alembic/          Database schema migration
examples/         Synthetic JSON and CSV
tests/            Automated regressions
docs/             Design, operator guide and verification documentation
```

## Verification

The approved G6 cumulative baseline passed **938 Python tests on Linux and Windows**, plus 22 JavaScript tests on Linux. Real browser verification covered ten screens, four viewport sizes, 88 screenshots and 78 layout checks. G7 independently verified the same offline release on Windows and Linux, including migration, sample imports and repeated normal launches.

To run the unchanged Python suite after installing dependencies:

```powershell
& $py -m pytest -q
```

On Windows, the symlink test requires permission to create directory symlinks; normal application use does not require elevation. See [verification guide](docs/release/Verification.md) for the original acceptance procedures. That guide preserves historical candidate wording; final G7 approval supersedes it. The dedicated delivery verifier requires the **original** release ZIP fully extracted with wheels and manifest, not this Git source checkout.

## Documentation

- [Project documentation (PDF)](docs/Project-Documentation.pdf)
- [Architecture and limits](docs/release/Architecture.md)
- [Operator guide](docs/release/Operator%20Guide.md)
- [Acceptance traceability](docs/release/Traceability.md)
- [Publication baseline and release integrity](docs/PUBLICATION.md)
- [Third-party notices](docs/release/Third-Party%20Notices.md)

## Limitations and future work

OpsIntel v1.0.0 is a local single-operator workspace, not a live telemetry collector or production SaaS. Its intelligence uses inspectable rules and statistics, not a trained ML model or LLM. It does not automatically execute remediation. Measured service health is independent of human incident resolution.

Developer/deployer identity and commit-level change traceability are proposed future enhancements, not current v1.0.0 functionality.

No project-wide open-source license has been selected. Third-party components retain their respective licenses.
