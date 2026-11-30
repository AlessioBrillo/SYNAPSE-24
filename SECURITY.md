# Security Policy — canonical

This is the single canonical security policy for SYNAPSE-24.
[`compliance/SECURITY.md`](compliance/SECURITY.md) is a short pointer to it.
The data-handling position is in [`compliance/PRIVACY.md`](compliance/PRIVACY.md).

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| master  | :white_check_mark: |

## Reporting a Vulnerability

SYNAPSE-24 is a research platform for 24/7 multimodal biosensing (ECG, PPG, IMU,
EEG, fNIRS). It is **not a medical device** and has no regulatory clearance.

If you discover a security vulnerability, please report it responsibly:

1. **Do not open a public issue.** Public issues expose the vulnerability before
   it can be fixed.
2. Preferred: report privately via GitHub Security Advisories
   (https://github.com/AlessioBrillo/SYNAPSE-24/security/advisories/new), or
   email the repository owner directly. If private reporting is unavailable,
   open a public issue titled **"Security contact request"** with **no
   technical details**; the maintainer will move the conversation private.
3. Include:
   - A clear description of the vulnerability and its impact
   - Steps to reproduce (firmware, host SDK, backend API, or CI/CD path)
   - Affected versions / commits
   - Possible mitigations or workarounds

## Scope

In scope:
- Firmware (ESP32 band / forearm / head / tier0) — BLE, FIT storage, OTA,
  provisioning, acquisition FSM
- Host SDK and pipeline (`src/synapse24`, `sdk/python`, `scripts`, `worker`,
  `backend`)
- CI/CD pipelines (`.woodpecker/ci.yml`, `.github/workflows`)
- Docker images and `docker-compose.yml`

Out of scope:
- Third-party data imported into the repository (public datasets such as
  WESAD, MIT-BIH, Sleep-EDF, DEAP) — report dataset issues to their original
  authors.
- Vulnerabilities in third-party dependencies that are not exploitable through
  SYNAPSE-24 (report those upstream).
- Physical hardware security (side-channel, JTAG, physical access to the pod).

Given the data handled (recorded XDF/LSL biosignals, BLE/Wi-Fi provisioning and
OTA flows), see [`compliance/PRIVACY.md`](compliance/PRIVACY.md) for the
data-handling position.

## What to expect

This is a small-maintainer research project: there is no contractual SLA. We
aim to acknowledge reports within 7 days and to agree a disclosure date with
the reporter, typically within 90 days. No bounties are offered (see Policy
below).

## Security Features

- **API authentication:** `SYNAPSE_API_TOKEN` bearer token protects all
  `/api/v1/*` endpoints (except `/api/health`). The API is open by default for
  local development — set the token before exposing the port to any network.
- **Path containment:** `backend/service.py` resolves and confines every
  client-supplied file path to allowed roots (`SYNAPSE_SESSIONS_DIR` plus
  `SYNAPSE_DATA_ROOTS`).
- **No hardcoded secrets:** Secrets are injected via environment variables or
  GitHub Actions secrets (`${{ secrets.X }}`). `.env` is gitignored; only
  `.env.example` is tracked.
- **Config files may contain BLE addresses / serial paths:** `config/*.local.yaml`
  and `config/secrets.yaml` are gitignored. Never commit real device addresses.
- **Signed releases:** Firmware releases are built via ESP-IDF CI; verify
  artifacts against the published checksums.

## Dependencies

Python dependencies are pinned in `uv.lock`. Dependabot is not currently
configured; review dependency updates manually before merging.

## Policy

We do not offer bounties or rewards for vulnerability reports at this time.
Reports are acknowledged and fixed on a best-effort basis as a research project.
