## What and why

<!-- One paragraph: the problem, and what this change does about it. Link the issue or increment doc. -->

## Gate

The gate is `.woodpecker/ci.yml`, not GitHub Actions (see `AGENTS.md`, "CI gate").

- [ ] Gate green on the final tree: `ci-local`, or `bash scripts/run_gate_locally.sh` on Windows
- [ ] Host C gate with **zero skips** (a skip is not a pass)
- [ ] Firmware touched? The six `firmware-band` variants build
- [ ] `contracts/` touched? `generate_contracts --check` green, the version bumped in
      `config/hardware.yaml`, and the Averyn re-pin noted (`scripts/check_averyn_pin.py`)

## Proven / not proven

<!-- What ran (host, container, board) and what did not. "Nothing ran on a board" is a valid answer. -->

## Docs

- [ ] `docs/hardware/STATUS.md` and the increment doc updated if the state of the project changed
