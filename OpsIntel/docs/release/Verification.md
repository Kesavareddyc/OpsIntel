# Verification and release-delivery acceptance

## Completed G1–G6 baseline (26 December 2026)

Approved G6 commit `8987900`, application/verification baseline `ccd7b51`;
G5 UI baseline `ddec77d`. The locked G1.6 implementation plan is the gate
authority. G1 architecture, G2 foundation/import, G3 engine, G4 transport,
G5 UI and G6 end-to-end verification have been approved. G7 release is
authorized, **not approved** pending delivered-artifact verification.
Product application, migrations, tests and shared pins are unchanged from
the approved checkpoint.

| Actual G6 check | Result |
|---|---|
| Linux CPython 3.12.16 / SQLite 3.55.0 | 29 exact offline pins, pip check, migration head, 938 passed, 22 JavaScript tests, independent live HTTP integration, repeated normal launch |
| Windows CPython 3.12.10 / SQLite 3.49.1 (AMD64) | 30 exact offline pins, pip check, 938 passed, no failures/errors/skips |
| Real Chrome 159.0.8154.113 / CDP 1.3 | Four browser groups, ten screens × four responsive sizes, 88 screenshots and visual acceptance |
| Windows normal launch, shutdown and restart | Two distinct actual servers, health GET/200, no dataset, unavailable KPIs, verified listener and graceful exits |
| Windows initial, before and after DB | Zero datasets, migration 0001_foundation, integrity ok, no FK violations, equal byte hash |
| G6-B01–B04 | Native skip link, owned port release, actual Windows worker identity, explicit SQLite cursor/connection lifetime and temp cleanup resolved |

Windows initial 937 passing tests and one fixture failure (symlink
WinError 1314) were retained in the private frozen record. The unchanged
targeted test and all 938 cumulative tests then passed with administrator
privileges for the fixture. A non-elevated run of that suite can fail on
Windows without permission to create directory symlinks. Normal launches
were separately operator-controlled; transcript does not independently
attest the token's elevation state. One existing StarletteDeprecationWarning
is retained; do not change pinned packages just to silence it. Linux
HTTP evidence is not a substitute for Windows real browser evidence.
No product defect was established during these corrections.

Private frozen proofs (digest for future audit):
- G6 actual Windows browser ZIP: `7c3f999edc64e3cf817a18045d064c433a1002fe07bb7824eec7c0699a974b00`.
- G6 final Windows clean verification ZIP: `82851e32d4becf4dd63c18c32a758da7efbdd0d3bf03552e100bc7044c765583`.
- G6 approved checkpoint ZIP: `b69ba46c8af5cc572c52b8aefd73435f50d72a11ed24bfb4459ab251308abf66`.
The complete approved evidence remains separately frozen. Private
console transcripts, local paths/runtime logs, prior source ZIPs and
existing databases/backups are not shipped in the clean release.
Synthetic prior browser fixtures necessary for the unchanged historical
tests and runner are preserved byte-for-byte at their required paths.
The representative screenshots contain only synthetic application displays.

## Verify the delivered release, not a prior development checkout

1. Compare the ZIP SHA-256 with the separate delivery review. Extract to
   a new folder; do not overwrite an existing checkout. The included
   release manifest lists every distributed file except itself and is
   checked by the delivery smoke probe.
2. Use the README's Windows **or** Linux commands. Hash-locked install
   from the included offline wheel directory, not an old venv or network
   package resolution. Check pip, explicit migration/head and /health.
3. Follow the normal browser walkthrough in the [Operator Guide](Operator%20Guide.md).
   A blank database has no active dataset. Create a synthetic demo only
   for the walkthrough and avoid destructive actions on any retained data.
4. The unchanged G6 runner can be repeated from the release:
   `python docs/G6-V01-end-to-end-verification.py --http-only`
   (while no normal app is listening). Uses disposable migrated DB, genuine
   processes, guards fixed port and checks import/restart/recovery. HTTP-only
   is **not** the browser test. The default invokes actual local Chrome/Edge
   using the existing CDP runner. Use the G1.6 acceptance checklist and
   review actual screenshots, not merely its status.
5. Full cumulative Python suite: from project root `python -m pytest -q`.
   On Windows first ensure the directory-symlink test fixture is allowed.
   If `WinError 1314` arises, use Developer Mode on a personal machine
   if appropriate, or administrator PowerShell **for the test suite only**
   (then return to normal PowerShell for application operation). Do not
   bypass a managed device policy, skip tests or weaken the test.
   Optional JS regression: if Node.js is installed, `node --test tests/*.cjs`
   (22 prior tests, no npm install required; Node not a runtime dependency).
6. To verify normal clean launches with the previously used Windows helper,
   create an evidence directory outside the extracted project, explicitly
   migrate an empty fresh DB, then call
   `python docs/release/verify-windows-clean.py --live <project-root> <evidence-dir>`.
   Use its exact prompts to launch/stop only your own app in a second
   normal PowerShell window twice. Its prior-checkpoint-only --setup mode
   is not for this release; follow the README's new clean setup instead.
   The dedicated candidate verifier is simpler: from an untouched extracted release run `py -3.12 docs/release/G7-V01-delivery-verification.py` (Windows) or `python3.12 docs/release/G7-V01-delivery-verification.py` (Linux). It checks the complete manifest, creates a new offline venv, migrates the empty DB, actually imports the samples in disposable storage, collects all 938 unchanged tests, performs focused frozen-fixture/runner tests, and verifies two normal launches and unchanged DB. Linux additionally repeats the actual G6 HTTP-only integration. The Windows path prompts for two operator-controlled launches using the earlier verified helper. This is a delivery smoke, not a second full 938-test or browser run. Upload the generated G7 evidence ZIP for review.

Windows symlink creation is only a fixture requirement. The app has no
administrator runtime requirement. Stop your own normal server before
any independent automated test requiring port 8000. Never terminate an
unknown process. If anything fails, preserve actual result/evidence and
do not claim G7 passed without review.

No remote account, GitHub push, paid subscription, cloud or production
deployment is part of this gate. No application distribution license was
selected by the operator; third-party licenses are retained in wheels
and the original Chart.js notice. No new license claim is made here.
