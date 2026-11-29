# MVP-2.13 — Real-device unblock

**Status:** implementation complete; hardware verification (G1) still open. No
board, sensor, radio or person was used in this increment. The tree is ready to
receive the first band; it is not evidence that the band works.

This increment closes the contradictions that made a correctly assembled
MVP-2.12 rig fail its own gate, and makes data recovery and device hand-over
survive a second PC.

## What changed

1. **AD0-high bands pass T04.** `bringup.firmware.build_variant` is the single
   source of truth for the expected ICM-20948 address: `band-bench` → `0x68`,
   `band-bench-ad0` → `0x69`. The firmware now publishes `build_variant` in the
   device-config readback and the gate compares it. `SYNAPSE_IMU_I2C_ADDR` has a
   Kconfig `range`, and the contract checks that every allowed address has both
   a flashable `--variant` and a `firmware-band` CI build (not just a test).
2. **Consent is bound to the band.** `session.device_serial` is compared with
   the DIS serial read before any LSL outlet or XDF exists; a mismatch hard
   fails. A human reference needs `--verified-by` on the command line: an
   untracked overlay can supply the measurement but cannot sign it.
3. **Invalid hardware truth stops the boot.** A config that fails
   `validate_config()` is never handed to the drivers, and a DIS identity that
   cannot be initialised is never advertised or used to seal a calibration
   record.
4. **Calibration travels with the unit.** `factory_calibrate.py --export`
   writes a hash- and serial-bound bundle; `validate_phase1_entry.py
   --calibration-record` verifies it instead of silently falling back to
   nominal Kconfig values.
5. **Recovery and evidence are fail-closed.** `check_phone_capture.py pull`
   accepts raw-only consent sessions and refuses truncated sidecar frames; FIT
   export derives the serial from the XDF `source_id` and refuses
   `SYN-000000`; the decoder no longer counts a malformed frame as both seen
   and rejected; worker jobs require a real SHA-256 (test-only bypass is
   explicit); `preflight.py` no longer converts generic "not found" failures
   into non-blocking SKIPs and its mypy step runs the gate's own commands.
6. **The first-day documents are executable.** The firmware always logs the
   I²C scan that T03 needs; the day-one guide sends only the two hand-measured
   rows to `--bench-values`; PROCUREMENT now lists the blocking charger, BLE
   dongle, skin prep and 1 % divider (budget €190).

## Verification

- `ruff check`, `ruff format --check`, the four mypy gate commands: green.
- `check_contract.py`: **192 checks OK**; generated contracts, interfaces and
  baseline claim: OK; phase-1 dry run: PASS.
- Full Python step replayed in the Linux gate container: 1684 passed, 23
  skipped, **84.49 %** coverage over `src`, `worker`, `backend`; scripts step
  86.34 %; SDK step 89.32 %.
- C host gate on Windows: 156 passed, 48 skipped (Windows Application Control
  blocks freshly built DLLs). A skip is not a pass. Replayed in the Linux gate
  container: **204 passed, 0 skipped, 0 failed**, plus the compiled JSON parser
  gate 2/2.
- `firmware-band` (six variants) is a server-side gate; it cannot run on this
  host and the Woodpecker CLI is not configured here, so its result must be
  read from the server before the PR is merged.

## Deferred to MVP-2.14+

30-minute dropped-frame and 150–600 mW executable gates, RMSSD/PPG RR gate,
T09 known-load evidence, product verification image, ESP-IDF pin enforcement,
WESAD baseline closure (issue #45), and a VCS tag for MVP-2.12.
