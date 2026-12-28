# MVP-3.5 — First radio: the board alone, and the bridge to Averyn

**Status: software and documents done. Nothing here ran on a board, a chip or a phone.**

## Why

Five audits made the firmware, the contract, the guides and the G1 verdict agree, and no board has ever been powered. What is left
unknown (the radio, the RAM, Windows, Android) does not get smaller by reading more code. One ESP32-S3 board without sensors can
answer it, days or weeks before the ECG front end arrives. Until now that board alone sent nothing: a missing sensor is skipped.

## What was wrong, and what changed

| # | Defect | Evidence | Change |
|---|---|---|---|
| D1 | Without sensors the band streams nothing, so the radio, the PC and Averyn could only be tried together with every driver | `synapse_sensors.c`, `synapse_power.c` | Image **`band-sim`**: the Kit 2.0 firmware with a known signal (75 bpm, band at rest) in place of the three drivers (`sensor_sim.c`, chosen in `synapse_kit.h`) |
| D2 | A simulated run could have closed rows of G1: the board, and so the serial, is the one of the real kit, and T06/T07 judge their own gates even when the run as a whole failed | `bench_suite.py` `heart_rate` | The gate `sensors_are_real` fails every live run of `band-sim`, also when the PC was told that a real kit is there; no evidence row, T04b or G1 verdict passes with it |
| D3 | Averyn's new phone export names the raw file `<id>.synapse-raw.bin`; `averyn_report.py` knew only the server's `<id>.raw.bin` and said that there was no recording | Averyn #339, `AllExported.kt` | Both names are read. A report no longer needs the upload; since Averyn #344 the consents are given on the phone too, so no server is needed |
| D4 | The IMU of the shopping list had no board named, and the usual one is out of stock | `PROCUREMENT.md` | Requirements and two candidates; two orders instead of one |

The contract did not change: **Averyn needs no re-pin**. The INA219 is not simulated: an invented power figure must not exist.

## Decisions (owner, 2026-12-27)

Board and phone first, sensors in parallel; a synthetic signal with a known answer; the two names accepted here; the double MTU
request measured before it is changed; the first of MAX30001 and MAX30003 that ships; a mock location for Averyn indoors;
encryption and bonding (PDR-10) in the next increment.

Superseded on 2026-12-28: no mock location is needed. Averyn (#344, #348) records an "Indoor" activity with no GPS fix and takes the
consents on the phone; read in its code, not run here with a band.

## Proven / not proven

- Proven on the host only: the simulated samples keep their time grid, also after a second without polls; through the C radio service, the
  SDK decoder and the Averyn report they give 75 bpm in the ECG, the infrared and the green light with nothing lost, and the band's own
  heart rate says 75 (`tests/test_firmware_sim_host.py`). No row passes on a simulated run (`tests/test_band_sim.py`).
- Not proven: everything in `FIRST_HARDWARE_DAY.md` §2c, which is the point of this increment.
- A suspicion, not a finding: the band and Averyn both ask for the ATT MTU, and a second answer could make Averyn discover the services
  twice and reconnect in a loop. §2c step 7 counts it.

## Gate

Windows host, 2026-12-28. This is the local equivalent, not a server run: the Woodpecker server does not start for this repository.

- Suite in sixteen blocks, plus the MIT-BIH baseline over 48 records on its own: **2020 passed, 21 skipped** (TensorFlow, real dataset
  downloads, one unwritten test, Windows paths), coverage 85.4 %. Two of the 2020 failed in their block and passed when run again: a pinned
  count of profiles, corrected, and LabRecorder not opening its streams within 60 s on a loaded PC.
- SDK: 70 passed, 89 %. Onboarding scripts: 188 passed, 80.2 % (the limit is 80).
- Host C gate, now 15 modules: 243 passed, **0 skipped**; parser group: 9 passed, 0 skipped.
- ruff, mypy, contract, interface and baseline checks, the dry run and the Averyn pin (12 files): green.
- **All eight firmware profiles compile** (ESP-IDF v5.5.5): `band-sim` from an empty build directory, the others on their existing ones, not
  clean as in CI.

## Debt carried

- With bonding, `CONFIG_BT_NIMBLE_MAX_CCCDS` (8) is less than the 11 characteristics that notify.
- What MVP-3.4 carries: a disconnection is a counted loss, Averyn refuses raw files over 48 MiB, automatic analysis from Averyn (L3), the PPG
  quality score, the stress classifier (#124).

## Next step

Order the board, the phone and the dongle, then `docs/hardware/FIRST_HARDWARE_DAY.md` §2c. Order the rest of the kit at the same time.
