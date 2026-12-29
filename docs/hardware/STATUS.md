# SYNAPSE-24 status — the single source of truth

This file is the authoritative status of the project. README, Roadmap,
AGENTS.md, CONTRIBUTING.md and the compliance documents point here instead of
keeping their own copy. If a number below changes, change it here first.

**Latest increment:** MVP-3.7 (one kit and simulated data told apart, in progress: documents brought up to the encrypted link and to the iPhone; `docs/increments/MVP3_7_ONE_KIT_REAL_DATA.md`; nothing ran on a board). Previous: MVP-3.6 (encrypted link: features, status, raw signals and configuration need a paired, encrypted link, contract 2.6; `docs/increments/MVP3_6_ENCRYPTED_LINK.md`; nothing ran on a board). Previous: MVP-3.5 (first radio: the image `band-sim` tries radio, memory, PC and Averyn on a board without sensors and can never close a row of G1, and the zip made on the phone by Averyn is read; `docs/increments/MVP3_5_FIRST_RADIO.md`; nothing ran on a board). Previous: MVP-3.4 (right kit: the parts and the wiring that light the green LED and wake the IMU, a radio stall shorter than the link timeout costs no data, the strap's mean belongs to the judged minutes, Averyn prepared before the parcel; `docs/increments/MVP3_4_RIGHT_KIT.md`; nothing ran on a board). Previous: MVP-3.3 (reachable verdict: `G1: PASS` can be reached with the documented commands, heart rate and PPG quality are judged where there is a pulse, the factory test no longer fails on USB, the Averyn report compares ECG, infrared and green; `docs/increments/MVP3_3_REACHABLE_VERDICT.md`; nothing ran on a board). Previous: MVP-3.2 (bench truth: a healthy kit no longer fails the bench for reasons of the PC; time zone, recorder, readback size, clock map, dropped link; `docs/increments/MVP3_2_BENCH_TRUTH.md`; nothing ran on a board). Previous: MVP-3.1 (bench and analysis: beats found in a noisy ECG, PPG on the sensor's clock, Kit 2.0 as the only bench path, a manual report from an Averyn export; `docs/increments/MVP3_1_BENCH_AND_ANALYSIS.md`; nothing ran on a board). Previous: MVP-3.0 (P1: audit decisions and the Kit 2.0 shopping list; P3: contract 2.5, one added stream `ppg_green`; P4: MAX30001/MAX30003, MAX30101 and ICM-42688-P drivers in the `band-kit2` image, compiled and host-tested against simulated chips; P6, worker side: HRV from the raw Averyn sidecar; `docs/increments/MVP3_0_KIT2.md`; nothing ran on a board). Previous: MVP-2.21 (day-one truth: contract 2.4 `link_start` makes a reconnect a reconnect, the calibration shell reads its input, a boot no longer reports a loss, OTA confirms only after a real window, the battery power path and the T10 kit are documented). MVP-2.20 (arrival truth: the status frame names its firmware, Averyn shows an unavailable battery and a modelled power as such). MVP-2.19 (first power-on: every sensor fault becomes visible and recoverable, the battery is no longer invented on a USB DevKit, a hung task is on the watchdog, and the Averyn pin follows contract 2.3).
**Last gate:** see `docs/increments/MVP3_6_ENCRYPTED_LINK.md` (local equivalent, no server run) for the result and `docs/increments/MVP2_21_DAY_ONE_TRUTH.md` for the exact
command sequence and result. MVP-2.18 (acceptance truth fixes: INA219 fallback, CLI arg
forwarding, G1 report freshness, T08 non-blocking, serial normalisation) is recorded in
`docs/increments/MVP2_18_ACCEPTANCE_TRUTH_FIXES.md`. MVP-2.17 (acceptance truth: T04b variant binding, soak
protection, report provenance, signed gain/noise evidence, executable power
and mode gates, and one `g1_acceptance.py` verdict over the evidence set).
is recorded in `docs/increments/MVP2_17_ACCEPTANCE_TRUTH.md`; MVP-2.16 (operative closure of bench acceptance)
is recorded in `docs/increments/MVP2_16_ACCEPTANCE_CLOSURE.md`; MVP-2.15
(executable acceptance) is recorded in
`docs/increments/MVP2_15_ACCEPTANCE_EXECUTABLE.md`; MVP-2.14 (first-device truth, recovery and signed-update
chain) is recorded in `docs/increments/MVP2_14_FIRST_DEVICE_TRUTH.md`;
MVP-2.13 (real-device unblock) is recorded in
`docs/increments/MVP2_13_REAL_DEVICE_UNBLOCK.md`;
MVP-2.12 (IMU address as a build variant) is recorded in
`docs/increments/MVP2_12_IMU_ADDRESS_VARIANT.md`; MVP-2.11 (host onboarding
fixes) in
`docs/increments/MVP2_11_HOST_ONBOARDING_FIXES.md`; MVP-2.10 (real-device onboarding
truth) in `docs/increments/MVP2_10_DEVICE_ONBOARDING_TRUTH.md`.
The previous increment (MVP-2.9, first-device readiness hardening)
is recorded in `docs/increments/MVP2_9_DEVICE_READY_HARDENING.md`;
MVP-2.8 (hardware readiness fixes)
is recorded in `docs/increments/MVP2_8_HARDWARE_READINESS_FIXES.md`; MVP-2.7
(first device onboarding) in `docs/increments/MVP2_7_FIRST_DEVICE_ONBOARDING.md`.
MVP-2.6 (readiness governance) is recorded in
`docs/increments/MVP2_6_READINESS_GOVERNANCE.md`.

## Gate status

| Gate | State | Evidence |
|---|---|---|
| G0 — toolchain | ✅ CLOSED | ESP-IDF v5.5.5; `tools/check_toolchain.py` READY |
| G1 — smoke kit | ⛔ OPEN on hardware | Software side closed; no board, sensor or radio has run |
| G2 — Cerelog EEG | ⛔ Not started | Blocked on G1 |
| G3 — system power target (5 mW) | ⛔ Not started | Kit estimate 250–425 mW lies within the 150–600 mW envelope, but is a **model, not measured**; blocking for the design freeze |
| Phase 0 baseline | ⚠️ PARTIAL | Measured on real data on 2026-12-24 (issue #45), outside the CI gate: WESAD 0.655 against a 0.80 target (missed), MIT-BIH closure records Se 0.9993 / PPV 0.9998 / RMSSD MAE 1.97 ms, Sleep-EDF median kappa 0.684. The stress classifier is not good enough to be used: `docs/hardware/READINESS_GATE.md` |

## What is proven

- Contract enforcement: `tools/check_contract.py`, `generate_contracts --check`,
  `check_interfaces`; flashed config is now read back in full and compared
  1:1 with `config/hardware.yaml`. Bench evidence now derives its verdict from
  the measurement (a fresh gate report, a parsed boot log), not from an exit
  code; per-unit profiles are written and verified by one command.
- Firmware: band-full, band-core, **band-bench**, **band-bench-ad0**, **band-kit2**,
  **band-sim**, band-full+RR and band-product: eight profiles in the CI step (`band-kit2` is new in MVP-3.0, `band-sim` in MVP-3.5). The bench image is the
  core smoke-kit profile with the factory shell enabled; `band-bench-ad0` is
  the same profile for an AD0-high (0x69) IMU; the product image does **not**
  register the raw research service.
- Host path: raw-frame parity, research service, XDF/FIT conformance, SDK and
  backend suites; C host gate with zero skips (204 passed / 0 skipped on the
  Windows host in MVP-2.14, and 204 / 0 in the Linux `ci-local` replay;
  `AGENTS.md` defines the 15 host-C modules and the separate compiled-parser
  gate).
- Per-unit calibration is bound to the DIS serial, versioned (v3) and
  records instrument, firmware, uncertainty and noise. The flashed-config gate
  now compares the *physical* IMU ODR read back by the band with the contract,
  and the manifest names `band-bench`, the only image with factory writes.
- Gate evidence is fail-closed: a short soak, a dry run, an all-skipped Phase-0
  gate and a crashed run can no longer produce a green G1 verdict. The G1
  acceptance rows are now executable: T09 (`g1_measure.py ina219`, ±5 % of
  1000×V/R in mA), T13 (`bench_suite.py drops-window`, 1800 s, zero drops) and
  T04b (`bench_suite.py config-readback`, three attempts, hashed payload) write
  signed evidence, and the 150–600 mW kit envelope is a required validator
  gate read from `config/hardware.yaml`. T08/RMSSD stays investigational in
  every tester document.
- Human HR/RMSSD references come from an allowlisted, untracked per-session
  overlay (`--session-overrides`); a first USB calibration cannot create a
  record the BLE path is forbidden to edit; the FIT export reads the session's
  own UTC/LSL anchor (canonical `lsl_t0_s`, with an alias for old reports).
- Both ICM-20948 AD0 addresses are build profiles (`band-bench` 0x68,
  `band-bench-ad0` 0x69), CI-built and contract-enforced; no bench operator
  edits Kconfig. The bringup config selects the profile and the gate compares
  the flashed `build_variant` and IMU address against it.
- Per-unit calibration now travels with the band as a hash- and serial-bound
  bundle; a missing, corrupt or foreign record fails T04 instead of falling
  back to nominal values. Consent is bound to the connected DIS serial, and a
  human reference requires a CLI signature independent of the overlay.
- Acceptance evidence is assembled by one command:
  `scripts/g1_acceptance.py` requires every T01…T13 + T04b row to be fresh,
  signed where a hand measurement is involved and consistent with the band
  serial; T08 stays investigational and never blocks, while `hr_accuracy`
  remains required. The bench suite refuses to overwrite a LabRecorder soak
  report, binds each gate report to the manifest serial and artifact hash,
  and T04b accepts the AD0-high build variant the band actually runs.
- First power-on behaviour (MVP-2.19), **in source and on the host only**: a failed
  ECG or IMU read leaves a hole in the sequence instead of shifting the timeline; the
  IMU is reset after a warm reset; the shared I2C bus is reset after a timed-out
  transfer (behavioural host test, `tests/test_firmware_w2_sensor_hardening.py`); the
  battery is reported as not available unless the divider is declared
  (`CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED`, on only in the product image); the main
  loop and the sensor tasks are on the task watchdog (reboot in the product image,
  report on the bench); a missing GPS module or a failed quality processor no longer
  reboot-loops the band. The firmware-only parts are guarded in the source by
  `tests/test_firmware_mvp2_19_first_power_on.py` and compiled by the `firmware-band`
  step, **not** run on a board.

- Reconnects (MVP-2.21), **on the host only**: the band flags the first frame of every stream on a new
  link (`link_start`, contract 2.4; host C test of the research service), and the Python decoder, the
  fixture oracle and the virtual band count it as a reconnect, not as a loss or a reboot.

- Acceptance path (MVP-3.3), **on the host only**: the documented commands, with a stand-in for the validator that keeps
  its real gate profiles, end in `G1: PASS` for a healthy kit and in `FAIL` without the heart-rate run.

- Radio stalls (MVP-3.4), **on the host only**: every raw stream keeps five seconds while the stack refuses its frames, longer than
  the 4 s after which the link is declared lost; a longer stall is a counted hole in its own place (host C test of the service).

- Simulated band (MVP-3.5), **on the host only**: the samples of `band-sim`, polled like the scheduler does, go through the C radio
  service, the SDK decoder and the Averyn report and come out as 75 bpm in every light with nothing lost. The hosts refuse that image as
  evidence.

- Soak recording (MVP-3.2): the real LabRecorderCLI 1.18.1 on this host, driven by the validator with a synthetic
  band in real time; not with a radio, and not for six hours.

## What is not proven

- No physical sensor, board, BLE link or phone has been exercised.
- Whether the ATT MTU, asked by both the band and the phone, makes some Androids reconnect in a loop (read in the code, to be counted on
  the board: `FIRST_HARDWARE_DAY.md` §2c, step 7).
- Pairing (MVP-3.6): that Windows and Android pair, reconnect after a power cycle and are refused when the places are full, and that BOOT
  clears the keys. Read in the NimBLE source and compiled; the rule "encrypted or nothing" is host-tested on the raw service table only.
- Averyn iOS on contract 2.4: written for Android, the backend and the web; iOS needs a Mac (Averyn #243).
- Real NimBLE long-read of the JSON readback (the host uses stubs). It now fits the 512 bytes of an ATT attribute; before MVP-3.2 it did not.
- Human data: no session has been recorded with consent yet. How large an ECG is on a single forearm is unknown.
- The path through Averyn (phone, export, `scripts/averyn_report.py`) with a real band: tested only on synthetic files.
- The internal RAM left on a real board with the larger radio buffers (the band logs it after 30 s), and how long a real radio stalls.
- That the chosen PPG board lights its green LED from 3.3 V: from the seller's page, not seen.
- Six-hour soak, INA219 known-load check, IMU bias at rest, PPG LED sweep.
- Whether ECG and the battery read still collide on the shared ADC1 unit
  (`adc_oneshot_read` returns `ESP_ERR_TIMEOUT` when the unit is busy: verified in the IDF
  source, never measured), and whether the 30 s task watchdog is the right timeout.
- Whether the I2C bus reset (which includes the ESP32-S3 hardware bus clear) frees a slave
  holding SDA low on a real bus.
- Security: the two Synapse services require an encrypted link with stored keys (PDR-10, implemented, not run on a radio), but pairing is
  Just Works (`sm_mitm = 0`, PDR-02): **accepted for the bench prototype only**. The residual MITM risk is not accepted for a shipped
  product. Only the maintainer wears the band until the pairing steps have passed on a board and in Averyn.

## Critical rules

1. No live recording without `--manifest` (pseudonym `S###` and consent).
2. `N/A` is not a pass on a live run; a missing readback field is `FAIL`.
3. Gate reports are append-only: `history.jsonl` plus `gate_report_<run_id>.json`.
4. Nothing in `data/`, `evidence/` or `data/calibration/` is committed.
5. Research platform, not a medical device. No diagnosis or clinical use.

## Documents

- `docs/hardware/PROCUREMENT.md` — what to buy and on which evidence.
- `docs/hardware/BRINGUP_SOP.md` — box-to-XDF procedure.
- `docs/hardware/SMOKE_KIT_V1.md` — the older kit, kept for reference.
- `docs/hardware/FIRST_HARDWARE_DAY.md` — what to do before the box arrives.
- `docs/hardware/SENSOR_CONFIG.md` — generated sensor matrix.
- `docs/testing/G1_TEST_MATRIX.md` — reproducible test IDs and criteria.
- `docs/product/DECISIONS.md` — open product risks, deliberately not implemented.
- `docs/product/DESIGN_FREEZE.md` — intended use, PDR owners/dates/criteria and
  the G1/G3 blocking gates (firmware design cannot be frozen yet).
- `docs/onboarding/TESTER_PLAYBOOK.md` — the tester's step-by-step manual.
- `compliance/COMPLIANCE.md`, `compliance/PRIVACY.md` — regulatory position.
