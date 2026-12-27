# Publish OpsIntel to GitHub

This ZIP contains a clean source-only folder named `OpsIntel`. Use it rather than uploading your original development checkout, which contains private history and archived verification files. The approved v1.0.0 release and backup remain untouched.

## 1. Create the repository

Sign in at https://github.com/new

- Repository name: OpsIntel
- Description: Local-first operations intelligence platform for anomaly detection, incident investigation and evidence-based recommendations.
- Select Private initially if you want to review before making it public; otherwise select Public if you have permission to publish the project and its contents.
- Do not initialize the repository with a README, .gitignore or license.
- Create the repository and copy the HTTPS repository URL.

No MIT or other project-wide license was added; choose one only if you want to grant the corresponding rights.

## 2. Push the source

Extract this ZIP into a **new** directory. Open PowerShell in the extracted inner `OpsIntel` folder (the one with README.md). Install Git for Windows if git --version is not available.

```powershell
git --version
git init -b main
git add .
git status --short
git commit -m "Initial public portfolio release of OpsIntel v1.0.0"
$repoUrl = Read-Host "Paste your empty GitHub repository HTTPS URL"
git remote add origin $repoUrl
git push -u origin main
git tag -a v1.0.0 -m "OpsIntel v1.0.0"
git push origin v1.0.0
```

Complete any Git Credential Manager browser sign-in prompt yourself. Do not paste passwords/tokens into chat or commit them. If Git asks for your commit identity, set your chosen display name and GitHub no-reply email locally in this repository, then repeat the commit command. If any command fails, stop and inspect the error; do not force-push.

## 3. Publish the offline release

On the repository, open Releases > Draft a new release, choose the existing v1.0.0 tag, and name the release OpsIntel v1.0.0. Attach the original, already approved OpsIntel-v1.0.0-Release.zip after reviewing its contents. It contains both offline dependency sets and the verified manifest. Its SHA-256 is recorded in docs/PUBLICATION.md. Do not upload the approved checkpoint ZIP, full private verification archives, or existing local databases.

Suggested release notes:
- Local-first telemetry investigation with 15 mandatory features and 10 functional screens.
- Python/FastAPI, SQLite/SQLAlchemy, Jinja2 and Chart.js.
- 938 passing cumulative tests on approved Linux and Windows G6 runs.
- G7 clean offline installation and repeated normal launches verified.

Optional: attach your recorded demo video separately or publish a viewable link and add it to README after you review it. Do not upload any recording containing personal details.

## 4. Review

Check the rendered README and screenshot, open the documentation PDF, verify source tree and tag, and download the release asset. Confirm no passwords, real incident/customer data, personal databases, or corporate-owned content has been uploaded. If you initially chose private, change visibility only after you are satisfied. Share the repository URL for the next review.

## Publication copy checks

- Verified all runtime/migration/test source and approved fixtures against the original release bytes.
- Collected 938 Python tests and passed 40 focused migration, transaction and historical evidence preservation checks on Linux using the already approved environment. This is not a new full-suite or G7 acceptance claim.
- Automated pattern checks found no common credential token, email or personal absolute machine path in text files; absence of matches is not an exhaustive privacy audit.
- Git metadata, private history, database and dependency wheels are excluded. Only curated synthetic historical test fixtures and demonstration screenshots are retained.
