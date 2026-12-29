# PROCUREMENT — What to buy, when, and on what evidence

This document is the output of the Hardware Readiness Gate. It exists so that
every euro spent is justified by a measurement already taken, not by a
prediction in `Roadmap.md`.

Scope is deliberately limited to **G1 and G2** (the smoke kit and the first EEG
rig). In-ear EEG, the forearm band, the compute hub, fNIRS and the EmotiBit
reference are deliberately excluded: each one has its own gate, and buying it
before the previous gate closes is how a project ends up with hardware nobody
can use.

## Kit 2.0 — the kit to order (it replaces the G1 table below)

> **Read this before ordering.** Order Kit 2.0, not the old table. Its firmware image is **`band-kit2`**
> (`--variant band-kit2`; wiring in `BRINGUP_SOP.md` §0). The other images still drive the old AD8232 / MAX30102 /
> ICM-20948 kit. Nothing below has been on a bench: the drivers were only tested against simulated chips.

| # | Part | Qty | Why this one |
|---|---|---|---|
| 1 | ESP32-S3 DevKitC-1 **N8R8** | 1 | Unchanged: PSRAM, I²C on GPIO 8/9, 26–37 are flash/PSRAM. One pod only (decision D4). |
| 2 | **MAX30001** ECG + bio-impedance breakout (SPI), e.g. ProtoCentral | 1 | Replaces AD8232. 18-bit ECG with hardware sampling clock and FIFO (no software ADC jitter, no ADC1 clash with the battery), hardware R-R detector, bio-impedance (respiration) channel, lead-off, 85 µW for ECG at 1.1 V (seller's figure). **The ProtoCentral breakout was on backorder on 2026-12-25**: see "ECG board availability" below before ordering. |
| 3 | **SparkFun SEN-16474** (MAX30101, Qwiic, I²C) | 1 | Replaces MAX30102. Adds the green LED, the wavelength that works best on a wrist; red/IR kept for SpO₂ research. **This exact board**, about $34: it is powered from 3.3 V and makes the LED supply itself (see "The green LED needs 5 V" below). |
| 4 | **ICM-42688-P** breakout (I²C), with **CS on a pin** (or already pulled up); see "Which IMU board" below | 1 | CS chooses the bus: it must be high for I²C (`BRINGUP_SOP.md` §0). Replaces the end-of-life ICM-20948. Hardware FIFO and ODR, lower power. No magnetometer by decision D3. |
| 5 | INA219 breakout | 1 | Unchanged (T09). |
| 6 | Ag/AgCl snap electrodes, 50-pack | 1 | Unchanged. Two per session (both wrists first, then a single forearm: `BRINGUP_SOP.md` §0). |
| 7 | **Chest-strap HR reference (BLE, e.g. Polar H10)** | 1 | New: the ±2 bpm HR criterion of the bench day needs a reference that is not a stopwatch. |
| 8 | Breadboard + jumpers, USB data cable (UART port), pull-ups, 1 % resistors, IPA swabs | as rows 6, 7, 11, 15, 16 below, **1 of each** | Unchanged items; one pod. |
| 9 | LiPo 500 mAh and 2000 mAh with protection, 2 charger boards, 1 buck-boost 3.3 V | as rows 8, 12, 13, 18 below, **one pod** | Unchanged items. |
| 10 | USB BLE adapter (dongle) | 1 | Unchanged: GATT notifications were never proven with the PC radio. |
| 11 | **Phone: the owner's iPhone, nothing to buy** (2026-12-29) | 0 | Averyn now does on iOS what it does on Android (consents on the phone, indoor, signals, one ZIP; Averyn #359), installed from Windows as an unsigned build (ADR-0046). It compiled and started on a simulator only: **no iPhone and no band have run it**. If its Bluetooth fails, buy an Android 13+ phone (a used Pixel or Samsung): the Android side has talked to the virtual band on an emulator. The phone blocks only the Averyn steps and nRF Connect, not the bench on the PC. |
| 12 | **Soldering iron, solder, 2.54 mm pin headers** (skip what you own) | 1 | The SEN-16474 comes with empty holes, and its INT signal is only on a hole, not on the Qwiic connector. Other breakouts often ship with loose headers too. A header pushed in without solder makes intermittent contact. |

**Two orders, not one.** *Now:* rows 1 (board), 10 (dongle) and a USB data cable. With the board alone the image
`band-sim` tries the radio, the memory, the PC, Averyn and the soak (`FIRST_HARDWARE_DAY.md` §2c). *At the same time, without waiting for
it:* everything else. When the sensors arrive only the drivers, the wiring and the body are new.

**Dropped from the old kit:** the second DevKit and its sensors (rows 10, 17), the third IMU, the AD8232 and MAX30102.
**ECG board availability (seller pages read on 2026-12-25, re-check before paying).** ProtoCentral MAX30001 (PC-MED-0307):
on backorder, ships in 12–15 days (it was out of stock on 2026-12-23). ProtoCentral MAX30003 (PC-MED-0306): on backorder, 7–10 days. Both carry a 1.8 V regulator and level
translators and take a 3.3 V supply. **Rule:** buy the MAX30001 if it is back in stock when you order; otherwise buy the
MAX30003 for the first bench day. It is the ECG-only sibling (18-bit ADC, R-R detector): the ECG chain is still exercised
and only bio-impedance waits. Do not hold the bench day for bio-impedance. Everything else on the list can be ordered
independently, but the `band-kit2` image drives all of it (compiled and host-tested,
never run on a chip).

**Another seller for the MAX30001 (read on 2026-12-27).** The ProtoCentral shop lists it as out of stock, while its
[Tindie page](https://www.tindie.com/products/protocentral/max30001-ecg-respirationbio-impedance-breakout/) shows it at $50 and
available. Same rule: the first of the two chips that really ships.

**The green LED needs 5 V.** The MAX30101 guarantees its green LED only with 4.5–5.5 V on the LED supply; red and infrared work
from 3.1 V. The kit has a single 3.3 V rail, so a breakout without its own step-up converter leaves the green LED dark or weak,
and the factory test cannot tell (it reads registers, not light). The SEN-16474 has a 1.8 V regulator and a 5 V step-up on board.
Sources, read on 2026-12-25: MAX30101 datasheet, Electrical Characteristics, "LED Supply Voltage"; SparkFun schematic v12 (PAM2401
converter, 3.3 V in, 5 V out to the LED pin). Both are linked from the seller's page.

**Beware of ICM-42688-P clones.** At least one distributor serves, under this name, the datasheet of a part with another
register map. The driver accepts only WHO_AM_I `0x47`. Buy a breakout that names TDK InvenSense as the maker.

**Which IMU board.** Requirements: chip marked TDK InvenSense, CS on a pin (or tied high), 3.3 V supply and logic, holes at 2.54 mm for the
breadboard. Candidates seen on 2026-12-27, **pinout and stock to be checked on the page before paying**:
[I42688-A on Lectronz](https://lectronz.com/products/i42688-a-icm-42688-p-6-axis-imu-breakout-10-5-mm) (CS on a pin, I²C, 1.8–3.3 V) and
[LogicalEdges on Tindie](https://www.tindie.com/products/led/icm-42688-p-ultra-low-power-imu-breakout/) (higher price: the chip is scarce).
The MIKROE 6DOF IMU 14 Click is no longer in stock.

Estimate **~€150–190** without the phone and the soldering gear (prices indicative, as in Caveats). A multimeter with an mA range is still required.

---

## Gate summary

| Gate | What it unlocks | Evidence required | State |
|---|---|---|---|
| **G0** | Any firmware work at all | `tools/check_toolchain.py` green; `firmware/esp32_band` compiles `band-core` in CI | ✅ **CLOSED 2026-10-12** — ESP-IDF v5.5.5 on the dev host; `band-core` and `band-full` both compile locally; CI pins v5.5.5 |
| **G1** | Order the Phase 2 rig (Cerelog) | Smoke kit passes the measurement SOP below | ⛔ Not started |
| **G2** | Anything beyond EEG (in-ear, hub, fNIRS, EmotiBit) | G1 + a full night of Cerelog co-recording in XDF | ⛔ Not started |

**G0 is the only thing standing in front of G1 and G2.** It was a software
problem with a zero-euro fix: install ESP-IDF and let the CI build job prove
the firmware. **Closed 2026-10-12** — see `docs/hardware/ESP-IDF_SETUP.md`
(pinned v5.5.5, reproducible download/submodule scripts under
`scripts/tools/`). Buying sensors before the firmware compiles means paying to
discover bench problems that cost nothing to find now — the first local
compile found three real defects (see the commit that closed the gate).

---

## G1 — Smoke kit v1 (superseded: do not order)

> Kept because the Kit 2.0 table refers to some of its rows (`SMOKE_KIT_V1.md`, historical: its images were removed in MVP-3.7).

Deliberately the *minimum* that proves the sensor → ADC → BLE → LSL → XDF
chain. GPS, temperature, FIT and OTA are explicitly **not** part of this: they
are product features, and needing them to boot would block bringup on parts
you have not bought. The `band-core` build variant exists for exactly this
reason.

| # | Part | Qty | Spec that matters | Est. EUR | Why this one |
|---|---|---|---|---|---|
| 1 | ESP32-S3 DevKitC-1 | 1 | **N8R8: 8 MB Flash + 8 MB PSRAM** | 12–15 | PSRAM is mandatory for the TFLM triage arena (~60 KB model + activations). ESP32-C3 has none and will OOM. ESP32-S3 has no GPIO 22–25 and GPIO 26–37 are flash/PSRAM on the N8R8, which is why the I²C bus is on 8/9. N8R8 (WROOM-1) is the mainstream module — do **not** buy N16R8V: that is WROOM-2 with 1.8 V octal flash/PSRAM, a different part for the same price. `partitions.csv` uses a 6 MB layout, which fits the 8 MB chip as-is. |
| 2 | AD8232 ECG breakout | 1 | Generic clone, snap-electrode header | 3–7 | The de-facto DIY single-lead front-end. Fine for HR/HRV; not diagnostic. |
| 3 | MAX30102 PPG breakout | 1 | Red + IR photodiode, I²C | 2–6 | Cheapest credible PPG. Shield from ambient light. |
| 4 | ICM-20948 breakout | **3** | 9-axis, I²C | 10–15 ea | ⚠️ **EOL**: TDK PCN-000570 (Mar 2026) — last-time-buy Apr 2026, last-time-ship **30 Oct 2026, already past**: only distributor and clone stock remains, which is fine for a one-off bringup rig, so buy 3 (one per pod, since T10 uses the accelerometer of both, plus one spare) **now**: every week makes the stock thinner, and the G1 rig needs these exact parts because the driver is written for them. A **firmware migration to ICM-42688-P (+ AK09918 magnetometer) or ICM-45608+ICT-15318 is a Phase-2 gated task** — no pin-compatible replacement and no driver exists in-tree yet. The ICM-42688-P driver (FIFO + interrupt, lower power) is the candidate for MVP-2.22: it moved twice because a driver for a part that is not on the bench cannot be proven. |
| 5 | Ag/AgCl snap electrodes | 50-pack | Gel, single-use | 8–15 | Skin prep is the single biggest determinant of ECG SNR. |
| 6 | Breadboard 830-pt + Dupont jumpers (M/M, M/F, F/F) | **2** | — | 15–25 ea | One for the Tier-0 rig, one for the two-pod sync bench (see the addendum below). |
| 7 | USB **data** cable for the board's **UART** port | **3** | Must carry data, not charge-only; **check the connector on the board you receive** (DevKitC-1 v1.0 is micro-USB, v1.1 is USB-C) | 3–5 | Charge-only cables are the #1 cause of "flash failed"; the third is for the second pod. Plug into the port marked **UART** (USB-to-UART bridge): the console, the flash and the factory shell are on UART0. The native **USB** port only mirrors the log. |
| 8 | LiPo 3.7 V 500 mAh, JST-PH 2-pin | **2** | With protection PCB | 5–8 | One for the untethered power measurement, one for the second pod's battery soak. |
| 9 | **INA219 current/power monitor breakout** | 1 | I²C, 0.1 Ω shunt, address 0x40 | 2–5 | Closes the energy budget: per-session measured current, streamed on the research service's POWER stream (`firmware/esp32_band/sensors/ina219.c`). A bench PSU reading is a one-off; the 24-hour feasibility claim needs the *actual* consumption logged with the recording. |
| 10 | **ESP32-S3 DevKitC-1 (second pod)** | 1 | N8R8, same as row 1 | 12–15 | The G1→G2 sync criterion is **pod↔pod** (head pod vs forearm hub) — impossible with one board. A second devkit running the same `band-bench` firmware, with its own sensors (row 17) and **no wire between the pods** for T10 (GPIO 10 is the G2 wired-sync line, not used on the bench: `BRINGUP_SOP.md` §3b), exercises the real scenario and produces the first two-pod XDF *before* the €350 Cerelog is ordered. |
| 11 | Resistor/capacitor kit + 4,7 kΩ pull-ups (pack) | 1 | — | 5–10 | The SOP assumes SDA/SCL pull-ups if your breakouts lack them (missing pull-ups read as `ESP_ERR_NOT_FOUND` on the PPG), and the INA219 check in §4a needs a known load. Not "if needed": they ARE needed the day the first sensor is silent. |
| 12 | LiPo 3.7 V **2000 mAh**, JST-PH 2-pin, with protection PCB | 1 | — | 10–15 | The kit envelope draws 150–600 mW (`docs/hardware/POWER_BUDGET.md`). At the 600 mW ceiling a 1000 mAh cell gives ~6.2 h nominal and ~5 h usable: the MVP **6-hour** soak would die mid-run. 2000 mAh gives ~10 h usable at the ceiling. Give the band its capacity with `factory_calibrate.py --battery 2000`. |
| 13 | **LiPo charger/protection board, JST-PH 2-pin** | 2 | 1 A charge, LiPo cut-off | 4–8 ea | BLOCKER for rows 8/12 and the 6 h soak: the SOP forbids charging a cell on the body or unattended, but a bare cell cannot be charged safely from the devkit. One per cell, so a soak can run while the spare charges. |
| 14 | **USB BLE adapter (dongle)** | 1 | BLE 5 central, Linux/Windows | 8–15 | BLOCKER for row 10 and G2: `FIRST_HARDWARE_DAY.md` only proved central *discovery* with the PC radio; it never proved GATT notifications, and the virtual-band radio rehearsal needs a dongle too. Without it the ≤10 ms pod↔pod result that gates the €350 order cannot be produced. |
| 15 | Isopropyl alcohol swabs | 1 pack | 70 % IPA | 2–4 | `BRINGUP_SOP.md` §3 cleans the skin before electrodes; it was assumed, never in the kit. |
| 16 | 1 % resistors for the 1000:1 divider | 1 pack | 10 kΩ + 10 Ω at 1 % | 3–6 | Row 11's generic pack is not guaranteed to be 1 %; the optional gain calibration (`BRINGUP_SOP.md` §4a.2) depends on it and is mandatory for the product. |
| 17 | **Second-pod sensors**: AD8232 + MAX30102 + INA219 | 1 each | Same parts as rows 2, 3, 9 | 8–16 | T10 needs only the second pod's accelerometer (row 4), but a pod with the full sensor set is the real scenario, a like-for-like spare for every breakout, and the same factory test on both units. |
| 18 | **3.3 V buck-boost regulator module** | **2** | TPS63020/TPS63001 class (Pololu S7V8F3 or equivalent), 2.7–5.5 V in, 3.3 V out, ≥ 500 mA | 5–10 ea | BLOCKER for every on-body step and the soak: a 4.2 V cell on the DevKit's 3V3 pin is above the ESP32-S3 limit (3.6 V), and through the 5V pin the on-board LDO drops out as the cell discharges. Wiring in `BRINGUP_SOP.md` §0. One per pod. |

**Subtotal: ~€150–245.** Budget **€245** (MVP-2.21 added the second-pod sensors, a third IMU and the buck-boost regulators; €190 before, €140 before that; the four earlier additions
are charging, the second radio, skin prep and the 1 % divider). Rows 13, 14 and 18
are **blocking**: without them the power measurement and the pod↔pod sync gate
cannot be closed even if every other row is green.

### Two additions to the kit, and the evidence for them

**A second ESP32 (row 10).** G2's criterion #1 is *≤10 ms residual drift over
30 minutes*, and the figure that matters for the Cerelog is pod↔pod alignment,
not pod↔host. Buying the €12 board now and rehearsing the two-pod sync bench
is the readiness-gate logic one level down: the problem costs €12 today
instead of €350 plus a weekend later.

**The INA219 (row 9).** Architecture.md §55-62 makes the energy budget a
functional requirement. Without the monitor the pod reports a tier *model*;
with it, the recording carries the measurement, and the SOP's power rows
become data instead of a single spot check. At 1 Hz it costs ~28 B/s against
its declared 64 B/s budget.

Budget: the rows above (including the four blocking prerequisites) bring the
original ~€100 contingency to **budget €245**, ordered in one shipment (CN
shipping is ~€5–7 per item, 2–4 weeks lead time).

### Not needed yet (deliberately excluded)

TMP117, MAX-M10S GPS, oscilloscope (optional: no G1 row needs one), a
Raspberry Pi. **A multimeter with an mA range is required** (wiring checks and the INA219
known-load check, `BRINGUP_SOP.md` §4a); a bench PSU is replaceable by a USB power meter,
and a signal generator is only needed for the optional ECG gain calibration.
`FIRST_HARDWARE_DAY.md` §1 lists the cheap substitutes if you own none of it. (A *second* ESP32 **is** included — see row 10 —
because the sync criterion that gates the Cerelog order needs two pods.)

---

## G2 — Phase 2 rig (order only after G1 passes)

### The EEG decision

This is the most expensive and least reversible purchase. The matrix below is
evaluated on criteria that **G1 will have measured**, not on vendor claims.

| Option | EUR (landed) | Channels | Fits our architecture | Why consider it |
|---|---|---|---|---|
| **Cerelog ESP-EEG** | ~350 | 8 (ADS1299) | **Yes — it is an ESP32 pod**, same BLE research-service contract, BrainFlow/LSL native | Same price as PiEEG with no Raspberry Pi requirement. Its ESP32 core means the research service and the sync protocol are already ours; `src/synapse24/hardware/cerelog.py` exists in-tree. |
| PiEEG 8-ch | ~325 + Pi 4/5 (~65) | 8 (ADS1299) | Partially — needs a Pi hub, and the firmware runs on the Pi, not on a pod | Good if you want the Pi as the long-term compute hub anyway. |
| OpenBCI Ganglion | ~625 + duty | 4 | Weakly — 4 channels only, US import tax can reach ~25% | Best validation pedigree, worst channel count per euro. |
| Muse S | ~295–495 | Consumer | No — different SDK, not raw BLE | Only for continuous sleep Tier-0 EEG, and its SDK needs a commercial licence if you monetise. |

**Recommendation: Cerelog ESP-EEG.** It is the only option that is both an
ADS1299 8-channel AFE *and* an ESP32, which means the exact firmware, BLE
contract and clock-sync path built for the Band can be reused for the head
pod instead of rebuilt around a Pi.

**Decision criteria to re-check at G1** (all measured, all must pass):
1. Does the smoke kit hold ≤10 ms residual drift over 30 min, **pod↔host and
   pod↔pod**? The pod↔pod number is measured on the two-pod bench of
   `BRINGUP_SOP.md` §3b (two devkits rigidly coupled; ACC cross-correlation
   — the method only works on a rigid bench, pods on different body sites
   never correlate). If it does not hold, the EEG rig's 1 ms Tier-1 budget is
   unreachable and the sync design must be fixed *before* spending €350 on a
   second pod.
2. Does raw PPG at 50 Hz fit the per-stream BLE budget with ECG at 500 Hz
   included (aggregate ~2.4 kB/s, per `hardware.yaml` `raw_frame`)? If not,
   either the rates or the framing change now — not after the Cerelog arrives.
3. Does the firmware hold zero dropped samples for 30 min continuous?
4. Does the measured Tier-0 draw sit inside the **budget-kit** envelope
   (150–600 mW, `docs/hardware/POWER_BUDGET.md`)? It is *expected* to miss
   the 5 mW T0 profile by two orders of magnitude: the kit streams raw. What
   matters is (a) the number is inside the envelope, and (b) the battery math
   on the measured figure — projected 24 h runtime vs. the
   `power_budget.hub_battery_mah` target — identifies the gap that G3
   (compress-before-transmit) has to close. The 5 mW profile is not a G1
   criterion and must not block the order.

### Explicitly deferred past G2

| Item | Est. EUR | Blocked on |
|---|---|---|
| EmotiBit (validated PPG/EDA/IMU/temp reference) | ~470 | G2. Its HRV and EDA agreement is contested in the independent Frontiers 2025 study, so treat it as infrastructure, not ground truth. |
| In-ear EEG satellite | ~200+ | G2 + the earbud paper's 600 h power claim reproduced on our own pod. |
| Compute hub (Pi 5) | ~65 | G2, unless you pick PiEEG above. |
| fNIRS (DIY-fNIRS ~$215 / OpenNIRScap ~$419) | 200–400 | Unbounded. Highest-effort, lowest-maturity modality; a research spike, not a deliverable. |

---

## Measurement SOP for G1

This is what turns "it works" into a gate. Instrumentation already on hand.

| # | Measurement | Instrument | Pass criterion |
|---|---|---|---|
| 1 | Idle current, deep sleep between BLE events | INA219 in series on the LiPo (USB unplugged); a bench PSU + series R or a USB power meter only for an off-body cross-check, never as the recorded baseline | No pass threshold at G1: the first measurement sets the baseline. Record it with its conditions (advertising interval, which sensors are powered, USB unplugged, INA219 in series) so the later runs are comparable; this is the number that decides 24 h feasibility. |
| 2 | Average Tier-0 current, streaming raw | Same | Inside the **budget-kit** envelope 150–600 mW mean (`docs/hardware/POWER_BUDGET.md` for the component derivation). The `hardware.yaml` 5 mW T0 profile is the optimised-system target and is explicitly NOT a G1 criterion. |
| 3 | BLE throughput, the raw research service | Host + `decoder.estimated_bytes()` | Per-stream budgets: ECG ≤1,1 kB/s, PPG ≤0,45 kB/s, each IMU sub-stream ≤0,32 kB/s; aggregate ≤3 kB/s sustained. The old "≤600 B/s" figure only ever applied to the PPG stream alone (raw volume of the full rig is ~2,3–2,4 kB/s — see `config/hardware.yaml` `raw_frame.*`). |
| 4 | **Dropped frames over 30 min** | `ResearchStreamDecoder.drops` | **Zero.** Any gap fails the recording — see `research_client.py`. |
| 5 | HR vs reference, electrodes on both wrists | Chest strap (Kit 2.0 row 7), or stopwatch + timer | MAE ≤ 2 bpm. |
| 6 | RMSSD vs NeuroKit2 reference on the same recording | NeuroKit2 | **INVESTIGATIONAL** (MVP-2.14): the measured value, the 5 ms threshold and the FAIL/PASS status stay in the gate report; a FAIL is investigational and does **NOT** block G1. `hr_accuracy` remains required. |
| 7 | PPG SQI / MAP, seated and still | `signal_quality.ppg` | SQI ≥ 0.3 sustained >30 s, MAP ≤ 0.5. |
| 8 | Clock residual drift vs host (pod↔host) **and pod↔pod** | `PodClockModel.status()` via the SYNC characteristic; ACC cross-correlation for pod↔pod | ≤10 ms (T0), ≤1 ms (T1). The pod↔pod number is the one that gates the Cerelog; Kit 2.0 has one pod, so it is not measured now. |
| 9 | XDF integrity | `utils.validate_xdf` | Zero dropped samples, monotonic timestamps. |
| 10 | On-device triage latency | Serial log | **Not applicable at G1**: the Edge AI module is off in every build variant (MVP-1.9 debt). Re-enable it, and its ≤5 ms per inference criterion, when the module is switched back on. |
| 11 | Measured Tier-0 power over the soak | POWER stream / `gate_report.json` (`measured_tier0_current_ma`, `measured_tier0_power_mw`, `measured_battery_pct`, `clock_residual_drift_ms`, `ble_throughput_bytes_per_s`, `dropped_frames` are filled automatically) | Inside the **budget-kit** envelope 150–600 mW (derivation: `docs/hardware/POWER_BUDGET.md`). NOT the 5 mW T0 profile: that is the optimised-system target, proven later by G3. The per-session figure is the input to the 24-hour model claim. |

The validator writes rows 3, 4, 8, 9 and 11 into the gate report — including the measured power rows (`measured_tier0_current_ma`, `measured_tier0_power_mw`, `measured_battery_pct`) decoded from the POWER stream of the recording itself.

Rows 1 and 2 are hand measurements and must be supplied through `--bench-values <file>` **together with `--verified-by <name>`**; `merge_bench_values()` refuses the run (exit 2, FAIL in history) when `--bench-values` is given without a verifier; with no `--bench-values` at all the rows stay unfilled (`value: null`). Rows 5, 6, 7 are computed by `g1_measure.py` / the quality gates, and row 10 is N/A at G1 (the Edge AI module is off in every build variant; `firmware/esp32_band/config/Kconfig` warns that its interpreter is not ready).

Row 4's executable window is `uv run python scripts/bench_suite.py drops-window --live --manifest <bench.json>` (**T13**: ≥1800 s, measured elapsed, zero drops; a 60 s green report is not enough). Row 8's full-readback harness is `uv run python scripts/bench_suite.py config-readback --serial <serial> --address <ble-addr>` (**T04b**: three attempts, hashed payload, contract keys, serial and build variant bound to the manifest). Both write signed `evidence/T1X_*.json` files; see `docs/testing/G1_TEST_MATRIX.md`.

`gate_report.json` is rewritten on every run: never type hand values into it. Use a per-run report path (`--gate-report data/live_validation/gate_report_<run>.json`) and keep the append-only `history.jsonl` as the record of every attempt.

Run it as:

```bash
uv run python tools/check_toolchain.py
uv run python tools/check_contract.py
uv run python scripts/validate_phase1_entry.py --live-hardware \
    --config config/hardware_bringup.yaml --manifest <consent-manifest.json> \
    --bench-values <bench-values.json> --verified-by "A. Brillo"
```

For the overnight MVP soak (6 h, battery, zero drops), run it through the bench
suite — that is the entry point that writes `evidence/T12_*.json`:

```bash
uv run python scripts/bench_suite.py soak --live \
    --manifest <consent-manifest.json> --duration 21600
```

`scripts/validate_phase1_entry.py --soak` on its own only writes
`data/live_validation/gate_report.json`; without the bench-suite wrapper there
is no T12 evidence file, so the row stays unproven. The soak's gate report must
show measured `elapsed_s >= 21600`, `rehearsal: false` and an artifact written
by LabRecorderCLI.

## Order of operations

1. **Today:** work the G0 blocker. Zero cost, and it is the only thing that
   can invalidate the entire kit order. (**G0 is CLOSED — 2026-10-12.**)
2. **Then:** order the smoke kit (rows above, one shipment).
3. **On arrival:** follow `docs/hardware/BRINGUP_SOP.md`, then run the SOP
   table above and record every number in `data/live_validation/`
   (`gate_report.json` is written by the validator; hand-measured rows go into
   a JSON file passed with `--bench-values <file> --verified-by <name>`, and a
   per-run `--gate-report <path>` keeps each attempt separate — never type
   values into `gate_report.json` by hand).
4. **When G1 passes:** order the Cerelog ESP-EEG with the criteria above
   re-checked — including the pod↔pod sync number and the measured power.
5. **When G2 passes:** the readme/roadmap status flips and the next gate's
   hardware becomes orderable.

## Caveats

- Prices are indicative EU street prices and move; generic-module pricing is
  volatile. Treat all figures as ranges.
- **Not a medical device.** None of this hardware has regulatory clearance, and
  nothing recorded with it may be used for diagnosis or clinical decisions.
- Shipping from CN adds ~€5–7 per item and roughly 2–4 weeks of lead time;
  order the full smoke kit in one shipment rather than piecemeal.
