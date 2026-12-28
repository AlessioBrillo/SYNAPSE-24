# Hardware Bringup SOP — from box to first valid XDF

The step-by-step procedure for **Kit 2.0** (G1): ESP32-S3, MAX30001 or MAX30003 (ECG), MAX30101 (PPG),
ICM-42688-P (IMU), INA219, image **`band-kit2`**. The older AD8232 / MAX30102 / ICM-20948 rig, its gain
calibration and the two-pod bench are in [`SMOKE_KIT_V1.md`](SMOKE_KIT_V1.md). Every step has an explicit
check; do not proceed past a failure, because a failure here is invisible later
as corrupted data rather than as a broken build.

> **Before anything else:** `uv run python tools/check_toolchain.py` must pass.
> If ESP-IDF is missing, stop and read `ESP-IDF_SETUP.md`. Building firmware
> without a toolchain check is how you burn an afternoon on a driver bug that
> was never installed.

> **Soak mode needs LabRecorderCLI.** The 6-hour soak (`--soak`) records
> continuously through LabRecorderCLI, which is *not* installable from this
> repository (it is the single writer for the real soak). Upstream publishes a
> **ZIP, not an installer**: download `LabRecorder-1.18.1-Win_x86_64.zip` from
> <https://github.com/labstreaminglayer/App-LabRecorder/releases> and extract it
> into `C:\Program Files\LabRecorder\` so that
> `C:\Program Files\LabRecorder\LabRecorderCLI.exe` exists — that is the first
> path `src/synapse24/utils/labrecorder.py` searches. Install the Visual C++
> Redistributable if the executable refuses to start. Then either leave it on
> PATH or point `SYNAPSE_LABRECORDER_CLI` at the `.exe`. Doing this after the rig
> is wired is a wasted evening; do it with the rest of the prerequisites.
> The 1.18.1 command line is the one this repository drives (checked with the real program in MVP-3.2);
> take that version, not a newer one.
> (`--soak-rehearsal` does not need the recorder: it writes a marked
> synthetic spool, and its output is never G1 evidence.)

> **Only the board has arrived?** Do not wait: `FIRST_HARDWARE_DAY.md` §2c tries the radio, the PC, the phone and the soak with the
> image `band-sim` (simulated sensors, 75 bpm). It closes no row of G1.

## Safety — read before touching an electrode

This rig is a research prototype, **not a medical device**, and it is built from
breadboard parts with no galvanic isolation. These rules are not optional:

1. **Electrodes on the body only when the board runs on its LiPo, with the USB cable
   unplugged.** A board on USB is referenced to a PC (and through its charger to
   mains); a body-worn ECG input in that loop has no isolation barrier. Flash,
   configure and read logs *before* the electrodes go on, then unplug.
2. **Live monitoring while wearing the rig is BLE only**, or a laptop on battery and
   not charging. If you must have USB while wearing electrodes, use a USB isolator
   rated for it (optional, not part of the kit) — never a bare cable.
3. **A signal generator or any mains-powered bench instrument is connected to the
   inputs only off the body** (the gain test of §4a). Never to a person.
4. **LiPo:** charge off the body and never unattended; use cells with a protection PCB;
   do not use a swollen, dented or hot cell; never short the JST; keep it out of the
   strap contact area.
5. **Electrodes:** single-use Ag/AgCl, clean dry skin, no broken or irritated skin;
   remove at the first sign of redness or itching; do not wear for more than the
   duration of the session you are running (the 6 h soak is the longest).

If any of these cannot be met for a step, skip the on-body part of that step and use
the generator/bench alternative.

## 0. Wiring

ESP32-S3 DevKitC-1 ← sensor breakouts. **I²C on GPIO 8 (SDA) / 9 (SCL)** —
these values are asserted by `tools/check_contract.py` against both the
manifest and the firmware. Do not substitute the classic ESP32 pair 21/22: GPIO 22-25 do not
exist on the S3 (21 does, and is free).

| Signal | GPIO |
|---|---|
| MAX30001 / MAX30003 SCLK | **12** |
| MAX30001 / MAX30003 SDI (MOSI) | **11** |
| MAX30001 / MAX30003 SDO (MISO) | **13** |
| MAX30001 / MAX30003 CS | **14** |
| MAX30101 + ICM-42688-P + INA219 SDA | **8** |
| MAX30101 + ICM-42688-P + INA219 SCL | **9** |
| MAX30101 INT | 5 |
| ICM-42688-P INT | 6 |
| ICM-42688-P **CS** | **3V3** (it chooses the bus: high = I²C, low = SPI and nothing answers at 0x68) |
| Battery divider (optional) | **4** (ADC1_CH3), not wired on the bench: the bench images report the battery as not available |
| All VCC | 3V3 (the PPG board must make its own 5 V for the green LED: `PROCUREMENT.md`, "The green LED needs 5 V") |
| All GND | GND |

I²C addresses: 0x57 (PPG), 0x68 (IMU, **AD0 tied low**: there is no 0x69 image for this kit), 0x40 (INA219). The ECG
interrupt pin is not used. GPIO 1 and 15 stay free; GPIO 10 is the G2 sync line, leave it unconnected.

> **GPIO 26-37 are not usable on the DevKitC-1 N8R8**: 26-32 are the SPI flash and 33-37 the octal PSRAM. Earlier revisions of this document put signals on GPIO 27, 34 and 36; do not wire those.
> The pin map is `config/hardware.yaml` / `firmware/esp32_band/config/Kconfig`;
> `tests/test_firmware_first_light.py` fails if two functions share a pin or one lands on 26-37.

**Power path on battery (every on-body step and the soak):**

```
LiPo+ ─► INA219 VIN+ │ INA219 VIN− ─► buck-boost VIN │ buck-boost 3V3 OUT ─► DevKit 3V3 pin
LiPo− ─────────────── GND (INA219, buck-boost, DevKit, every sensor) ────────────────────
```

- The regulator is a **3.3 V buck-boost** (PROCUREMENT row 18). A charged cell is 4.2 V, above
  the ESP32-S3's 3.6 V limit, so it never goes on the 3V3 pin directly; on the 5V pin the
  DevKit's LDO drops out as the cell falls below ~3.6 V and the rail sags.
- **USB unplugged** while the regulator feeds 3V3: with both, the DevKit's LDO and the module
  drive the same rail. Flash and configure on USB with the battery disconnected, then swap.
- The INA219 sits on the **battery side**, so it measures what the cell delivers (regulator
  losses included), which is what the soak runtime depends on.
- The battery divider (GPIO 4) is not wired on the bench: the bench images report the battery
  as not available.
- **Every run judged by the validator is on battery, off the body too** (T05, T11, T12, T13): on USB the
  current does not go through the INA219 and `measured_power_in_kit_envelope` fails.

**INA219 goes in series with the rig's supply, not on a tap.** The monitor
measures the current through its shunt: battery+ → INA219 `VIN+`, INA219
`VIN−` → the regulator that feeds the ESP32-S3 and every sensor (diagram above). With
only the I²C wires attached the POWER stream will happily report `0 mA`, and a
zero reading is indistinguishable from a working measurement. Before the first
session, verify the reading against a **known load** (a resistor drawing a
known current from the same rail); the ratio measured/expected must be ~1
(§4a). The 0.1 Ω shunt and address 0x40 are declared once in
`config/hardware.yaml` (`metadata.ina219_config`); `tools/generate_contracts.py`
generates the C macros the driver uses, and `tools/check_contract.py` fails on
drift. Do not edit Kconfig to change a shunt: change the contract.

Add 4.7 kΩ pull-ups on SDA/SCL if your breakouts do not include them — a
missing pull-up presents as `ESP_ERR_NOT_FOUND` on the PPG PART_ID. **The common purple
MAX30102 breakout pulls SDA/SCL up to its own 1.8 V regulator**: on a 3.3 V bus the other
parts may not read a 1.8 V high reliably. Check with the multimeter (SDA idle, nothing
transmitting): if it reads ~1.8 V, cut or remove that breakout's pull-ups (or move them to
3.3 V) and keep the 4.7 kΩ to 3V3.

**USB port.** The DevKitC-1 has two: use the one marked **UART** (USB-to-UART bridge) for
flashing, the monitor and the factory shell, which all live on UART0. The native **USB**
port only mirrors the log (`CONFIG_ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG`).

**Electrodes: two, no right-leg drive.** The driver biases both inputs inside the chip, so a third electrode has
nowhere to go. Clean the skin with alcohol and let it dry.

| Placement | ECGN (minus) | ECGP (plus) | Use |
|---|---|---|---|
| **A. Lead I** (first) | right wrist | left wrist | proves the chain: front end, firmware, radio, analysis |
| **B. Single forearm** (after A works) | near the elbow | near the wrist | an experiment, not a gate |

Placement B is where a wristband would sit. Both electrodes are then on the same side of the heart, so the signal is
expected to be very small; no measurement on this rig says how small. Starting there would make "no beats" ambiguous between
a broken chain and an absent signal, which is why A comes first. R waves pointing down only mean the two leads are swapped.

## 0b. Device identity and calibration

The band advertises a stable serial built from the **full six MAC bytes**
(`SYN-` + 12 hex) at first boot and kept in NVS. The log line `SYNAPSE_ID`
prints it; copy it into `SYNAPSE_FOREARM_SERIAL_ID` before recording. The
validator binds to that serial (and derives the LSL `source_id`) instead of
taking the first device whose name contains `SYNAPSE`; with two bands on the
bench an ambiguous scan is an error, not a guess.

The **`band-kit2`** image already enables `CONFIG_SYNAPSE_FACTORY_MODE=y`, so
the USB serial console offers a calibration shell (`help` lists it) without
`menuconfig`. The host drivers are:

```bash
uv run python scripts/factory_calibrate.py --port COM3 --dump
uv run python scripts/factory_calibrate.py --port COM3 \
    --led 1F,1F --battery 2000 --operator "<name>" \
    --instrument "<multimeter-id>" --fw "<fw-version>" --uncertainty 1 --reboot
```

`--battery` is the capacity of the cell that is fitted (the kit has 500 and 2000 mAh); repeat the command when you change it.

There is no `--gain-json` on Kit 2.0: the ECG gain is fixed in the chip and the record's gain is ignored. The band still
refuses a record without an uncertainty: give the multimeter's, in percent (the instrument the battery capacity and the INA219
check rest on).

`--instrument`, `--fw`, `--uncertainty` and `--operator` are the provenance the
BLE write is only allowed to *edit*, not to create; `--reboot` makes the band
apply the record before any recording.

> **On the first bench day stop here: configure over USB only and do not pair the PC.** The band keeps no keys
> (`sm_bonding = 0`), the PC does: after a pairing it may try to encrypt the next connection with a key the band has
> forgotten, and the link drops. Not tried on a board. If it happens, remove the band from the PC's Bluetooth settings.

> **PREFLIGHT — pair in the OS before the BLE writes below.** The device-config
> characteristic is marked `WRITE_ENC`, so `bleak` cannot write it over an
> unpaired link. Preflight: open the host's Bluetooth settings, pair the band,
> confirm it shows as paired, and only then run `device_profile.py configure`.
> **Failure message:** if the write raises a BLE pairing/encryption error (for
> example `NotPairedError`, "Insufficient Authentication" or ATT error `0x05`),
> stop; do not edit the config or reflash — pair the band on *this* host and
> adapter, then repeat. The firmware uses Just Works (`sm_mitm = 0`) with
> **no bonding** (`sm_bonding = 0`, no key store), so pairing is per connection:
> a new host or adapter must pair again. The firmware **does not report or
> verify the link's encryption state** — a successful `device_profile.py verify`
> proves the NVS record, not a security property. Just Works keeps out a
> passive eavesdropper but is not MITM-protected and must not be described as a
> shipped security posture (see `../../compliance/PRIVACY.md`).

```bash
# Over BLE, with atomic readback verification (OS pairing already done):
uv run python scripts/device_profile.py configure <serial> --address <ble-addr> \
    --profile profile.json
# After the reboot signalled by pending_reboot: 1:
uv run python scripts/device_profile.py verify <serial> --address <ble-addr>
```

Commands write a versioned, CRC-checked NVS record that the sensor layer
applies before configuring the drivers: PPG red and IR LED currents (the green one is fixed by the build), IMU zero
offsets and the fitted cell capacity. `cal erase` returns the band to Kconfig
defaults. A profile write sets `pending_reboot: 1` in the readback: reboot the
band before recording, or `device_profile.py verify` fails. The resulting
`data/calibration/<serial>.json` is manufacturing data and is not committed.
Because the host gate T04 trusts that file, it must travel with the band: on the
calibrating PC export a hash-bound bundle, hand it to the tester with the unit,
and pass it to every live run on the other machine.

```bash
uv run python scripts/factory_calibrate.py --serial <serial> \
    --export data/calibration/<serial>.transport.json
uv run python scripts/validate_phase1_entry.py --live-hardware --manifest <manifest> \
    --calibration-record data/calibration/<serial>.transport.json
```

A missing bundle, a wrong serial or a modified record fails the gate instead
of silently falling back to nominal Kconfig values.
Writing per-unit values over BLE is allowed **only when a USB-factory-calibrated
record with complete provenance already exists** for that serial (operator,
instrument, firmware version, gain uncertainty); BLE may then edit only that
provenance-bearing record — it cannot create a new calibrations from scratch,
and it must not be used to overwrite values that were not measured. `feature_rate_hz` is **session-only**: it is not
persisted into the record or the band's NVS.

Keep the nominal configuration frozen for G1 (ECG gain 20 at 500 Hz, PPG 50 Hz / 6.2 mA,
IMU 8 g / 500 dps). Record the bench sweep of LED current vs perfusion index
and the T2 IMU clipping check in the calibration JSON; change a nominal value
only with a new deliberate contract update, never mid-session.

The POWER stream's frame flag bit 1 (`power_is_model`) says whether a current
came from the INA219 or from the conservative kit model (425 mW). The G1 power
gate fails when any POWER frame carries the model bit: a target is not a
measurement.

## 1. Build and flash

```bash
rm -f firmware/esp32_band/sdkconfig   # a stale sdkconfig overrides the defaults
uv run python tools/check_contract.py
uv run python scripts/build_and_flash_firmware.py --variant band-kit2 \
    --port COM3 --clean --monitor
```

In the monitor press **Ctrl+T, then Ctrl+L**: the log also goes to `firmware/esp32_band/log.<name>.<date>.txt`, the file T03
wants (`bench_suite.py sensors --log <file>`, within five minutes). Press EN on the board to log a whole boot, Ctrl+] to leave.

Expected first-boot sequence:

```
I (xxx) SYNAPSE_BAND: === Synapse Band v1 Starting ===
I (xxx) synapse_i2c: port 0 up: SDA=8 SCL=9 400000 Hz
I (xxx) SYNAPSE_SENSORS: Sensors initialized (ECG:500Hz, PPG:50Hz, IMU:50Hz) [band-kit2]
I (xxx) SYNAPSE_RESEARCH: research service registered (7 streams, raw samples only)
I (xxx) INA219: INA219 ready at 0x40 (bus 3.70 V, shunt 0.100 ohm)
I (xxx) SYNAPSE_POWER: INA219 power monitor active: measured current telemetry enabled
I (xxx) SYNAPSE_POWER: power telemetry sink attached
I (xxx) SYNAPSE_BAND: Entering main loop
```

The `synapse_i2c` line shows the wiring the firmware actually uses (the one bus of the PPG, IMU
and INA219; it is configuration, `CONFIG_SYNAPSE_I2C_*`, validated at boot). A sensor that does
not answer is reported (`<sensor> init failed ... continuing without it`) and skipped: the band
keeps running and the rest keeps streaming. During a capture, `ECG input stuck` means the signal
has been constant for ~2 s (front end not converting): that is not a quiet ECG. The ECG driver also names a
wrong chip (`INFO reads ...`), a missing 32.768 kHz clock (`the PLL does not lock`) and a register that does not
read back what was written, which is how a loose SPI wire shows.

`[band-kit2]` must appear — it is the core profile with the Kit 2.0 drivers and the factory
shell enabled. If GPS/Temp lines appear, the wrong variant was built. A stale
`[band-bench]` or `[band-core]` here is equally wrong (they drive the old kit): the boot log prints the variant that
was actually compiled. The INA219 lines appear only when the monitor is stocked and
answering at 0x40; without it the rig still boots and reports the current
figure as a tier-model estimate rather than a measurement — the SOP's power
row then says so instead of inventing a number.

### 1a. When a sensor does not come up, and the factory test

If the PPG or the IMU fails to initialise, the boot log also lists who *does* answer on the I²C
bus (`I2C scan: 0x57 answers (...)` …). That separates the causes that used to look alike:
`nobody answers` is power, wiring or pull-ups; a part answering at another address is an address
setting (the IMU AD0 pin must be low: 0x68); the right address answering with a failed init is
the part itself.

The **factory test** is the whole check of an assembled band in one run. It is
already enabled by the `band-kit2` image (`CONFIG_SYNAPSE_FACTORY_MODE`; it is
off in the product image). Flash that variant and leave the band **still on the
bench with no electrodes on it** (USB is fine then; the safety rule
at the top is about electrodes on a body). It takes about 13 s and prints (the values are illustrative: no band has run it yet):

```
I (xxx) FACTORY: [PASS] init_ppg: ...
I (xxx) FACTORY: [PASS] i2c_ppg: 0x57 answers
I (xxx) FACTORY: [PASS] i2c_imu: 0x68 answers
I (xxx) FACTORY: [PASS] selftest_ppg: id 0x15, die 27.5 C, LED 1F/1F, FIFO running
I (xxx) FACTORY: [PASS] selftest_imu: id 0x47, |a|=1.00 g at rest
I (xxx) FACTORY: [PASS] selftest_ecg: INFO 5xxxxx, configuration intact, lead-off yes
I (xxx) FACTORY: [PASS] selftest_power_monitor: CONFIG 0x...., CAL 0x...., bus 0.00 V: battery not connected
I (xxx) FACTORY: [PASS] stream_ppg: 500 samples in 10 s (50 Hz), mean IR 61234
I (xxx) FACTORY: FACTORY RESULT: PASS (... checks)
```

A MAX30102 mounted by mistake passes too: it has the same identity as the MAX30101, and its "green" channel is then
ambient light. So does a board that cannot power its green LED: the test reads registers, not light. Check the light itself:
the green LED must be lit now, and in the first recording with a still finger on the sensor the green column of the report
(§3c) must give a heart rate that agrees with the strap.

Every line is `[PASS]` or `[FAIL]` with the number that decided it, and the last line is the
verdict. What a `[FAIL]` means: `init_*` the sensor did not initialise (read the lines above it);
`i2c_*` nothing answers at that address; `selftest_*` the part answers but is not healthy (the
detail says which check: identity, a die temperature out of range, LED registers that lost their
value, a FIFO that does not move, a band that is not at rest, an ECG front end or an
INA219 that lost its configuration); `stream_*` a stream delivered less than 80 % of its rate in 10 s.

`battery not connected` is the right answer here: on USB the battery is unplugged (§0). That the INA219 sits on the supply is
proved on battery, by T09 and by the power gates.

What it does **not** prove: accuracy (that is §4a), the ECG signal (a station has no electrodes;
the ECG stream is checked for delivery only, and `lead-off` / `stuck` are shown for information),
or the IMU against the datasheet self-test (not implemented; the check is a static sanity test at
rest). The registers printed are only those that are safe to read while the band runs: the
PPG FIFO and interrupt-status registers are never read by the
dump, because reading them changes the part's state. The BLE report and a switch that needs no
reflash come with the BLE configuration (contract 2.5).

## 2. Confirm the pod is discoverable

Point `nRF Connect` (or the host client) at the research service
`A1B2C3D4-E5F6-4A7B-8C9D-0E1F2A3B4C70` and confirm eight characteristics exist:
ECG, PPG, ACC, GYRO, MAG, POWER, PPG_GREEN, SYNC. **Seven notify**; on this kit **six notify** something
(ECG, PPG, PPG_GREEN, ACC, GYRO, POWER) and MAG stays silent, because the IMU has no magnetometer. SYNC is READ/WRITE — clock sync
is an explicit read/write, not a subscription: do **not** subscribe to it for
notify, the validator refuses it (`_subscribe_characteristics` in `scripts/validate_phase1_entry.py`).

If the service is absent, the firmware is not the one you think it is: the
research service is registered only when `CONFIG_SYNAPSE_FEATURE_RESEARCH_SERVICE=y`,
which `sdkconfig.defaults.core` sets.

## 3. Capture and validate

> **Safety:** unplug USB before the electrodes go on (see *Safety* above). The
> capture runs over BLE; the PC never needs a cable to the board for this step.

```bash
export SYNAPSE_FOREARM_BLE="aa:bb:cc:dd:ee:ff"   # or leave as auto
# A human session needs "kind": "human", consent and a pseudonym (S###).
# An off-body bench run uses "kind": "bench" with an operator and a serial
# instead; it must never declare a subject or a consent that did not happen.
uv run python scripts/validate_phase1_entry.py --live-hardware \
    --manifest data/sessions/2026-11-26/manifest.json \
    --config config/hardware_bringup.yaml --duration 300 \
    --calibration-record data/calibration/<serial>.transport.json
# Hand-measured rows belong to the same run and need a verifier:
#   ... --bench-values data/bench/values.json --verified-by "<maintainer>"
# The reference R-peaks (RMSSD) live in an untracked
# per-session overlay, never in the tracked config:
#   ... --session-overrides data/sessions/2026-11-26/session_overrides.yaml
```

**Order of the first day on the body.** Stop at the first red step.

1. Placement A, seated and still, 5 minutes, with the chest strap worn at the same time and read on its own app or watch.
   This one run writes T06, T07 and T08:

   ```bash
   uv run python scripts/bench_suite.py heart-rate --live --manifest data/sessions/<date>/manifest.json \
       --verified-by "<maintainer>" \
       --calibration-record data/calibration/<serial>.transport.json
   ```

   When the recording ends the command prints its first and last minute and asks for the strap's mean **over those same
   minutes**: read it on the strap's app and type it. A pulse counted during the run is the fallback. The band's own figure is
   not shown before you answer. Only the RMSSD reference still comes from `--session-overrides` (below). Its report is `gate_report_heart_rate.json`, apart from the soak's.
2. Measure how large the heartbeat is, and keep the output with the session:

   ```bash
   uv run python scripts/g1_measure.py ecg <capture.xdf>
   ```

3. Placement A again, 10 minutes, seated, this time recorded with **Averyn on Android** (consents
   `signal_quality` and `raw_signals`; given on the phone; activity type "Indoor": §3c). Export the account from Averyn and compare the report with the strap (§3c).
4. Placement B, 5 minutes, same command as step 2. It passes nothing and fails nothing: write down beats found, `r_wave_uv`
   and `noise_uv`, and compare them with A. Those numbers decide where the electrodes of a band can go.

The validator must report, in this order:
1. streams resolved with the expected rates (ECG 500, PPG 50, green 50, ACC 50, GYRO 50),
2. HR within MAE ≤ 2 bpm of the strap's mean over the same minutes, asked when
   the recording ends (`--ask-hr`, which `bench_suite.py heart-rate` always
   passes). Without an answer the gate is N/A and a live run FAILS,
3. RMSSD against the 5 ms MAE threshold on a NeuroKit2 reference from the same
   recording — `validation.ground_truth_ecg_path` in that same overlay points to
   an `.npz` with key `r_peaks`. The measured MAE, the threshold and the
   PASS/FAIL status are always reported, but this gate is **INVESTIGATIONAL**
   (MVP-2.14): a FAIL, or an N/A from a missing reference, does **not** block G1.
   Row 2 (`hr_accuracy`) is different: it is required, and a live run without
   `manual_hr_bpm` FAILS,
4. PPG SQI ≥ 0.3 and MAP ≤ 0.5 sustained > 30 s,
5. **zero dropped frames**,
6. XDF round-trip valid and timestamps monotonic — on a soak this is the
   LabRecorder file itself, not a second XDF rebuilt from the spool,
7. measured INA219 POWER frames (a tier model does not count),
8. the pod's boot-time configuration matching `config/hardware.yaml`, read
   from its device-config characteristic.

The ECG stream in the validator's XDF is now written in **µV**, the same unit
`scripts/g1_measure.py` uses for the gain and noise numbers: do not apply a
gain a second time when comparing the recording with the bench measurements
(§4a).

Every gate has a status: PASS, FAIL or N/A. **N/A is not a pass** — the live
profile requires the HR, PPG-quality, zero-loss, config and POWER gates
of `PROCUREMENT.md`, so a missing
HR reference, a silent POWER stream or a pod that cannot report its
configuration fails the run. Row 6 (RMSSD) is the deliberate exception: it is
reported with its measurement but investigational, so neither FAIL nor N/A
blocks G1. Tier-1 sync and EEG quality are N/A until a second pod and the
Cerelog are actually connected.
`tier0_sync_10ms` is measured and reported, not required, while there is one pod: its figure is the PC's radio.
A BLE link that drops ends the run at once and fails it (`ble_link_held`); start again.
Step 5 is the one people skip. A recording with a hole is worse than a
recording that stopped, because the hole is silent. `ResearchStreamDecoder`
counts it; do not override it.

**Per-session references (`--session-overrides`).** Row 3 above needs a
reference `.npz`. It is a hand measurement, so it
must not be edited into the tracked `config/hardware_bringup.yaml`. Put it in
`data/sessions/<date>/session_overrides.yaml` (gitignored) instead:

```yaml
validation:
  ground_truth_ecg_path: r_peaks.npz   # relative to this file
  verified_by: "A. Brillo"
```

It requires the CLI `--verified-by`. `heart-rate` refuses a `manual_hr_bpm` written here: read before the run, it
would belong to another recording. A missing RMSSD reference is
reported as N/A and is **investigational**: it never blocks G1 and never
becomes a free PASS. Only the allowlisted keys are accepted — an overlay that tries to change
a rate, a pin, a gate list or the contract is refused, not merged. The verifier
is copied into the gate report and the append-only history.

### 3a. Staged stream subscription (BLE budget triage)

The full rig streams ~2,3–2,4 kB/s sustained (ECG 1,1 + PPG 0,44 + green 0,22 + ACC and GYRO 0,64;
see `config/hardware.yaml` `raw_frame.*`). That fits the physical link with
MTU 247 + DLE, but if measurement 4 (dropped frames) is non-zero it means the
negotiated link is under-performing. Debug in stages by commenting
characteristics out of `config/hardware_bringup.yaml` `bringup.ble`:

1. First run: **ECG only** (~1,0 kB/s). Zero drops here → the link and the
   frame path are sound; the fault is capacity, not correctness.
2. Second run: ECG + PPG (~1,4 kB/s).
3. Third run: everything, including green and the two IMU sub-streams.

Before blaming capacity, check that **DLE was negotiated** (link-layer packets of 251 B, not the default 27 B): `nRF Connect` shows it under the connection ("Data Length"). The firmware already requests it on connect (`ble_gap_set_data_len(conn_handle, 251, 2120)` in `ble_gatt_server.c`): if the peer still reports 27 B, the limitation is the host adapter or the phone, not a missing firmware call. Do not add a second data-length request to the research service.

### 3b. Two-pod bench

Not part of Kit 2.0, which is one pod (decision D4): T10 is reported as N/A. The procedure is kept in
[`SMOKE_KIT_V1.md`](SMOKE_KIT_V1.md) for the day a second pod exists.

### 3c. From an Averyn recording to a report

Averyn stores the raw band frames and does not analyse them yet. Until it calls the worker by itself, the bridge is manual:

0. Use an Averyn build from `main` at `d9b81ca` or later. Choose the band in Settings › Sensors, give the consents in Settings ›
   Health data from sensors, and record with the activity type **Indoor**: it starts at once. Every other type waits for a
   satellite fix within 50 m and stores nothing until then.
1. Export from Averyn and save the zip on this PC: the account export of the web site, or the zip the Android app writes from its
   settings with everything recorded on the phone (no upload needed).
2. ```bash
   uv run python scripts/averyn_report.py export.zip --out data/sessions/averyn
   ```
3. Read `data/sessions/averyn/<activity id>.md`: per 30 s window, heart rate from the ECG, the infrared and the green light,
   RMSSD from the ECG, motion and recorded share; then frames per stream, losses and band restarts. A dash means "not
   measurable". The light's heart rate is a measurement only where it agrees with the ECG or the strap: the detector finds
   beats in noise too. Without an ECG board the report still has the light's columns.

**Pass:** the heart rate agrees with the strap within 2 bpm, and every lost frame has a reason you can name (you walked away,
you restarted the band). Use it on your own recordings only: the output is health data, stays on this PC and is never committed.

## 4. Record the numbers

The validator writes `data/live_validation/gate_report.json` with the values it
measures — current per tier, throughput, drift, HR/RMSSD errors, SQI/MAP.
**Never type hand values into that file**: hand measurements go into
`--bench-values <file> --verified-by "<name>"` and human references into the
untracked `--session-overrides` file. Use `--gate-report <per-run path>` to keep
each attempt separate and `history.jsonl` as the append-only record.
`PROCUREMENT.md` treats those numbers as the only legitimate basis for the
Phase 2 order.

### 4a. Bench characterization (before wearing the rig)

Three cheap bench numbers that make the G1 dataset interpretable later (the
noise and gain tools write signed `evidence/T14_*.json` and `T15_*.json` and
exit 0 on PASS / 1 on FAIL):

1. **ECG noise floor**: no electrodes, the ECGP and ECGN leads shorted together,
   60 s of recording. Record the std of the stream, in µV.
   **Pass (provisional): std ≤ 30 µV on the stream as emitted.** The tool reports `true_noise_uv == std_uv`: the wire
   already carries electrode-referred µV. The bound was set for the older front end and is loose for this one: record the
   first real value and tighten the bound in this file with the reason. If it misses, look for a floating lead, USB noise or
   wiring before touching the threshold.
   Record it with
   `uv run python scripts/g1_measure.py noise <capture.xdf> --verified-by "<verifier>"`:
   signed `evidence/T14_*.json`, exit 0 on PASS / 1 on FAIL.
2. **ECG gain**: nothing to do. It is fixed in the chip; T15 is N/A on this kit.
3. **I²C sanity**: if the PPG or IMU is absent from the boot log, add 4,7 kΩ
   pull-ups on SDA/SCL before replacing sensors — see the troubleshooting
   table. (The kit assumes your breakouts include them; if not, add them
   before blaming the sensors.)
4. **INA219 reality check**: with the known load from §0 (wiring), the POWER
   stream's `current_ma` must match the resistor's expected current within
   **±5 %**; a zero or wildly low reading means the shunt is miswired, not
   that the pod is efficient. Procedure: use a 1 % resistor of about 100 Ω
   (≈ 37 mA at 3.7 V), measure the rail voltage `V` with the multimeter, expected
   current = `1000 × V / R` mA (`V / R` is amperes; the POWER stream and the tool
   work in mA); the INA219 reading **with the load minus without it** must be
   within ±5 % of that. Run `uv run python scripts/g1_measure.py ina219 --voltage-v <V>
   --resistance-ohm <R> --current-with-load-ma <I₁> --current-without-load-ma <I₀>
   --verified-by "<name>"`: it writes the signed `evidence/T09_*.json` and refuses
   bad inputs instead of printing a number. (With the 0.1 Ω shunt, 37 mA is a 3.7 mV drop, well above
   the INA219's 10 µV step.)
5. **RR from the PPG (`CONFIG_SYNAPSE_RR_ENABLE`, off until this is done).** On the body, so
   battery only and USB unplugged (see *Safety*). Record 5 minutes seated
   with the PPG on a fingertip and a reference ECG (the band's own ECG in placement A is
   enough) at the same time, with the RR switched on. Compare the intervals the band publishes
   (`rr_last`, in 1/1024 s) with the ECG R-R intervals beat by beat: the mean absolute error must
   be under 15 ms and RMSSD within 15 ms of the ECG's. If it is not, tune the thresholds in
   `firmware/esp32_band/signal_quality/synapse_rr.h` (amplitude floor, 20 % tolerance, 75 % clean
   share) and `firmware/esp32_band/main/synapse_feature_map.h` (SQI 0.5, motion 0.3), repeat, and only then enable the flag
   in the product build. The detector has only ever seen synthetic pulses
   (`tests/test_firmware_s5_rr.py`).

### 4b. Motion session (informational, not a gate)

Record 5 minutes of walking plus desk-tapping while wearing the rig. This is
**not** a G1 pass criterion (the gate is seated-and-still per `PROCUREMENT.md`),
but it is the first real data the motion gate (`Architecture.md §74`) will ever
have seen. Save it alongside the gate report; do not let it annul a green run.

## 5. Soak test — the MVP bar

The SOP's 30-minute zero-drop run is a proxy. The project promises 24/7
Tier-0, and the pod's 32-bit microsecond timestamp wraps every ~71.6 minutes —
so only a multi-hour run exercises `DeviceClock` for real. (The wrap path is
also exercised in CI by `tests/test_live_wrap_timecompression.py` — 10 hours
of device clock compressed into milliseconds, with the wrap flag on *and*
off — so the bench run is the physical confirmation, not the only witness.)

**MVP criterion: one 6-hour continuous recording (overnight is fine) with
zero dropped frames, monotonic XDF, and the pod on battery.** Passing that,
plus the SOP numbers in `data/live_validation/gate_report.json`, is what
unlocks the G2 order.

There are exactly two soak modes, and only one of them counts:

| Mode | Command | What it proves |
|---|---|---|
| **Real soak (`--soak`)** — the G1 evidence | `uv run python scripts/bench_suite.py soak --live --manifest data/sessions/<id>/manifest.json --duration 21600 --calibration-record data/calibration/<serial>.transport.json` | six physical hours on the pod: radio, ring, clock wrap, battery. Writes the XDF through LabRecorderCLI (single writer, see the note at the top) and the gate report to `data/live_validation/gate_report.json` (override with `--gate-report`) |
| **Rehearsal (`--soak-rehearsal`)** — machinery proof only | `uv run python scripts/validate_phase1_entry.py --config config/hardware_bringup.yaml --duration 300 --soak-rehearsal` | the same validation loop and gate-report path over a deterministic synthetic spool, runnable in CI and without LabRecorderCLI. Its artifact marks itself (`rehearsal: true`, `source: "spool (synthetic rehearsal)"`) and is **never** G1 evidence |

The two flags are mutually exclusive — the script refuses the combination.
A rehearsal run is for CI and for verifying the harness before the real
overnight run; its gate report carries `rehearsal: true`, and
`tests/test_soak_truthfulness.py` pins that no rehearsal-row report can
be presented as the 6-hour soak.

The soak judges integrity, duration, power and configuration. Heart rate and PPG quality are **not** required of it: they are
judged on the seated five minutes (§3), because over six hours one movement would fail them. So it may run on the table with a
`bench` manifest, or worn.

When it ends the PC checks the recorded file for a few minutes. Leave the window open.

Two rules that keep the bar honest:

- **Zero means zero.** Any dropped frame fails the run; a recording with a
  hole is worse than one that stopped, because the hole is silent. If drops
  appear, diagnose with the staged subscription of §3a (ECG first), fix the
  cause, and **re-run** — every attempt goes into the gate report, green or
  red. A half-empty history is a signal; a deleted history is a lie.
- **Size the battery before the run, not after.** The kit envelope is
  150–600 mW (`docs/hardware/POWER_BUDGET.md`): on a 500 mAh cell (about
  1.85 Wh at 3.7 V) that is 3.1–12.3 h of runtime, so the worst case does not
  reach 6 h. A soak that dies at hour three is a gate that never
  ran. Use the 2000 mAh cell from the kit for the 6-hour soak, or log the
  battery percentage at start and end (`measured_battery_pct`) and say so. The
  firmware divides the charge it has consumed by the **per-unit** `battery_mah`
  (1000 by default): if the cell you fit is not 1000 mAh, write its
  measured capacity with `factory_calibrate.py --battery <mAh> --reboot` (or
  `device_profile.py configure` after the USB record exists): editing
  menuconfig alone changes the compile-time default, not the value the band
  reports.

### 5a. What the bench must show about the loss counters

The pod reports the loss in two independent ways, and the bench has to look
at both (they answer different questions):

| Where | What it means | What to do when it is not zero |
|---|---|---|
| **Sequence gap** in the host log (`dropped_frames` of the gate report) | whole frames the stack accepted that never reached the host (a refused frame is retried with the same number): the host sees a hole in the 16-bit sequence | a hole in the sequence is a radio/bandwidth problem: shorten the connection interval, subscribe to fewer streams, re-run |
| **`dropped` byte** in the frame header (byte 11) | samples lost for that stream since the previous frame, saturated at 255 | the pod's ring overflowed or a frame could not be encoded: the flush threshold does not fit the radio budget — reduce the number of subscribed streams |
| **`dropped_frames`** in the Status record | notifications the BLE stack refused or had no buffer for. Nothing is lost by them (the frame is retried with the same sequence number and its samples stay queued), so neither a hole nor a `dropped` byte shows | a count that keeps growing is a congested link: it ends in a ring overflow and then in a `dropped` byte. Treat it as the early warning, not as a loss |

The counters are not interchangeable. A hole in the sequence is a frame the
stack accepted that never reached the host. A `dropped` byte is data the pod
discarded itself (ring overflow), with or without a hole. A refused
notification shows only in `dropped_frames`. All three must be zero for the
run to count, and the `dropped` byte is in *samples*, not in values: a
3-channel stream loses 4 samples, not 12 values.

### 5b. How to read the advertisement on the bench

The pod advertises **21 bytes** (flags + the 128-bit consumer service UUID)
and answers the scan request with **18 bytes** (the complete name
`SYNAPSE-BAND` + the 16-bit Heart Rate UUID). If a scanner shows a name
without the service UUID, or a payload longer than 31 bytes, the build is
not the one this SOP describes: check that the firmware was flashed from
`firmware/esp32_band` with the `band-kit2` variant, and that the UUIDs came
from the generated contract header
(`uv run python tools/generate_contracts.py --check` must pass).

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ESP_ERR_NOT_FOUND` on PPG PART_ID | I²C wiring or missing pull-ups | Verify GPIO 8/9, add 4.7 kΩ pull-ups. The boot log's `I2C scan` lines say whether anything answers and at which address (§1a) |
| `nothing answers at 0x68`, the PPG at 0x57 is fine | The IMU's CS pin is low or floating: the chip is in SPI mode | Wire CS to 3V3 and power-cycle the board. At 0x69 instead: AD0 is high, tie it to GND |
| Green LED dark, red LED lit (look inside the sensor window: the SEN-16474 also has a small red **power** LED elsewhere on the board, always on) | The PPG board has no 5 V for the green LED | Use the board in `PROCUREMENT.md` row 3; red and infrared stay valid |
| `[FAIL]` in the factory test | See §1a for what each line means | Fix the line named; the number in it is the measurement that failed |
| `[band-kit2]` missing from the boot log | Wrong build variant (stale image) | Rebuild with `--variant band-kit2` |
| `INFO reads 0x000000` or `0xFFFFFF`, PPG/IMU fine | SPI wiring or an unpowered front end | Verify 3V3/GND and GPIO 11-14; swap MOSI and MISO if in doubt |
| `the PLL does not lock` | The board gives the chip no 32.768 kHz clock | Check the breakout's crystal or clock option; without it the ECG rate would be anything |
| `lead_off` stays high with electrodes on | Dry electrode, loose snap | Clean the skin, new electrodes |
| No beats in placement B, beats in placement A | Probably no signal there, not a fault | Record it as the result of step 4 of §3 |
| Research service absent | `RESEARCH_SERVICE` disabled or wrong firmware | Check `sdkconfig.defaults.core` |
| HR reads 0 or 200+ bpm | Electrode contact / motion | Clean skin, snug electrodes, hold still |
| Dropped frames > 0 | BLE budget exceeded | Reduce the streams you subscribe to |
| Timestamps jump backwards | 32-bit wrap mishandled | Confirm `DeviceClock` is in the path |

## References

- `SMOKE_KIT_V1.md` — the older kit, its gain calibration, the two-pod bench
- `ESP-IDF_SETUP.md` — toolchain and build variants
- `PROCUREMENT.md` — the gates and the measurement SOP
- `POWER_BUDGET.md` — the two energy budgets (kit measured vs system target)
- `../../config/hardware.yaml` — the contract every pin and rate comes from
