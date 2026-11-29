# MVP-2.14 — First-device truth, recovery and signed-update chain

**Status:** implementation complete on this branch; hardware verification (G1)
still open. No board, sensor, radio, phone or person was used in this
increment. The tree is *more trustworthy* before the first band arrives; it is
not evidence that the band works.

## What changed

1. **A band without identity cannot be mistaken for one.** The firmware checks
   `esp_efuse_mac_get_default()` and refuses to boot on an error or an all-zero
   MAC (`app_main.c`); `serial_valid()` rejects `SYN-000000000000`; host
   `verify_transport()` and the live validator reject empty, malformed or zero
   serials. With an explicit BLE address the DIS read is now the only proof of
   which band produced the samples, and it fails closed on a live run instead
   of falling back to the manifest value.
2. **One image selector.** `bringup.firmware.build_variant` is the only
   `build_variant` in the tree. `check_contract.py` fails if a hardware pod
   restates it. All six CI-built variants are flashable, including
   `band-full+RR`; `--flash-only` refuses an image whose metadata variant or
   SHA-256 does not match the selection.
3. **T08 is honest.** PPG RMSSD has a known limit (~5x ECG on BIDMC 02 with
   every detector tried). `rmssd_accuracy` is now *investigational*: its
   measured MAE, threshold and FAIL/PASS status stay in the gate report, but a
   FAIL no longer blocks G1 and is never rewritten as a PASS. HR accuracy stays
   required.
4. **Data recovery exists.** `scripts/recover_capture.py` turns a phone sidecar
   and raw frames into XDF (optionally FIT), verifies hashes, refuses truncated
   frames, and fails closed on missing consent/pseudonym for human data.
   `validate_xdf()` now reports per-stream gap statistics, pairwise cross-stream
   overlap and declared-vs-encoded format width; oversized files skip the raw
   scan rather than running out of memory. `resample_labels` and the EEG alpha
   ratio semantics were corrected together with the tests that pinned them.
5. **A signed OTA chain (verification only).** `synapse_ota.c` no longer marks
   a candidate image valid on first boot: `app_main.c` calls
   `synapse_ota_confirm()` after 30 s with all active sensors healthy and no
   *new* loss. The bootloader rollback option is enabled in `band-full`
   defaults (`BOOTLOADER_APP_ROLLBACK_ENABLE=y`). ESP-IDF 5.5.5 has no
   `APP_OTA_LIMIT`, so `synapse_ota.c` applies the three-strike policy with the
   native OTA APIs; it is exercised only once a transfer path actually writes
   an image in `PENDING_VERIFY` state. Bundles
   are Ed25519-verified against a pinned public key before acceptance.
   `scripts/ota_sign.py` signs, verifies and emits the public-key header.
   **No remote transfer is implemented** and `band-product` still compiles
   `FEATURE_OTA=n`.
6. **The runbooks no longer contradict themselves.** One gain procedure
   (generator 1 Vpp through a 1000:1 divider = 1 mVpp at the electrodes), one
   gain.json path, one uncertainty; LabRecorder is a ZIP extracted into
   `C:\Program Files\LabRecorder\`; T01 records measured values (marking +
   photo, ohms + meter, cell voltages, I²C source) instead of five boolean
   ticks; AD0 selection is a maintainer action on a preflashed image; the
   dataset-ingestion skill advertises only APIs that exist.
7. **Product governance started.** `docs/product/DESIGN_FREEZE.md` assigns an
   owner, date and acceptance criterion to all eight PDRs and makes G1/G3
   blocking; `compliance/EXTERNAL_DEPENDENCIES.md` states that the product app
   lives in Averyn, which contracts are pinned, and what is not.

## Verification (final tree, 2026-11-29)

- `ruff check` and `ruff format --check`: green over 343 files.
- `mypy`: green over `synapse24`, the SDK, `worker` and `backend`.
- `check_contract.py`: **199 checks OK**; `generate_contracts --check`,
  `check_interfaces.py`, `check_baseline_claim.py`: green; phase-1 dry run PASS.
- Full suite in 14 memory-safe chunks on the final tree: **1579 passed, 179
  skipped**, coverage **84.18 %** over `src`/`worker`/`backend` (≥80 %). The
  Windows host intermittently refuses to load freshly built C DLLs, which
  turns host-C tests into skips; those same tests ran **204 passed / 0 skipped**
  in the Linux `ci-local` replay and in a separate Windows run. The remaining
  skips are dataset-absent and TensorFlow-gated tests.
- Device-onboarding scripts suite: **106 passed, 85.96 %** (≥80 %). SDK suite:
  **70 passed, 89.41 %** (≥80 %). OTA signing suite: **8 passed**, including
  RFC 8032 vector, tampered image, wrong key and header tampering.
- Firmware host C gate: **204 passed, 0 skipped, 0 failed**; compiled-parser
  gate: **2 passed, 0 skipped**. `gcc_probe.py`: green. No Linux replay was
  needed because this host produced zero skips.

## Not proven / deferred

- No physical sensor, board, BLE link, phone or human session; G1 remains open.
- The `firmware-band` ESP-IDF step is a server gate. `woodpecker-cli` is not
  configured on this host, so its result still has to be read from the server
  before the gate can be called green.
- The Ed25519 verifier is built from mbedTLS bignum/SHA-512 primitives because
  ESP-IDF 5.5.5's mbedTLS has no EdDSA backend. It passes an RFC 8032 vector
  and host tamper tests, but needs an independent cryptographic review before
  any product image enables OTA. PDR-01's acceptance criterion says so.
- The key pinned in `synapse_ota_pubkey.h` is the **test-only `prod_like`
  fixture** whose private half is committed under `tests/fixtures/`. It is
  suitable for bench verification, never for a shipped image: regenerate the
  header from the offline release key before enabling `FEATURE_OTA`.
- Averyn's commit is not pinned (no checked-out tree here); WESAD remains
  `partial` (issue #45) with an explicit "hash not pinned" failure instead of a
  fake checksum; remote OTA transfer, 150-600 mW executable gates, the 6 h
  soak, INA219 known-load check, PPG LED sweep and RMSSD/PPG RR gate are
  unchanged.
