# Smoke kit v1 (AD8232, MAX30102, ICM-20948) — kept for reference

**Not the kit to order.** Kit 2.0 replaced it (`PROCUREMENT.md`, `BRINGUP_SOP.md`). Its drivers and images (`band-bench`,
`band-bench-ad0`) are still built and tested, so a rig made of these parts still works with the sections below. Everything not
listed here (safety, power, flashing, soak, evidence) is the same as in `BRINGUP_SOP.md`. Before any bench tool, set
`SYNAPSE_BUILD_VARIANT=band-bench` (or `band-bench-ad0`): the default is Kit 2.0.

## Wiring

| Signal | GPIO |
|---|---|
| AD8232 OUTPUT | **1** (ADC1_CH0) |
| AD8232 LO+ (lead-off) | **15** (optional, see below) |
| Battery divider (optional) | **4** (ADC1_CH3). Not wired on a DevKit powered over USB: the build then keeps `CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED` off (the default of every bench image) and the battery is reported as not available. Wire it **and** set that option to `y` in `sdkconfig.defaults.core` to read it |
| MAX30102 + ICM-20948 + INA219 SDA | **8** |
| MAX30102 + ICM-20948 + INA219 SCL | **9** |
| MAX30102 INT | 5 |
| ICM-20948 INT | 6 |
| Wired sync (two-pod bench only) | **10** |
| All VCC | 3V3 |
| All GND | GND |

Electrodes: RA (red) proximal near the elbow, LA (yellow) distal near the wrist, RL (green) on a bony prominence as reference.
The advice of `BRINGUP_SOP.md` §0 applies here too: prove the chain on the two wrists first.

> **`ecg_config.gpio_lead_off: 15` in `hardware.yaml` is optional.** The driver
> uses it as the lead-off sense pin (LO+; the AD8232 breakouts expose LO+ and
> LO− separately, OR them through two diodes if you want both). The pin is
> pulled **down**: if your clone has no LO pin, leave GPIO 15 unconnected and it
> reads "contact" — the `lead_off` flag of the frames then stays 0, which means
> "not flagged", not "contact verified". (It used to be pulled up and read
> "lead-off" for ever.) The ECG stream is never gated on it. After a real
> lead-off (≥ 1 s) followed by steady contact the driver measures the ECG bias
> again, which takes one second without ECG samples (reported as a gap in
> `dropped`). With the pin unwired nothing ever flags a lead-off, so that re-measure never
> happens either: start the band with the electrodes already applied (the bias is measured
> in the first second). Or set `gpio_lead_off: -1`.
> It used to be GPIO 4, which is also the battery-divider input: do not share them.

The ECG mid-rail is not forced at boot: the driver measures it again after a lead-off. The output saturates at about
+1.3 / −1.5 mV (nominal). `ECG flat or stuck at a rail` from the start means the band started with the electrodes off: apply
them and restart. With the AD8232 unpowered the ECG reads 0: verify 3V3/GND, and never ground the module's LO outputs.

## IMU address

**AD0 tied high (0x69).** Do not edit Kconfig or `hardware.yaml` on the bench.
Flash the precompiled `band-bench-ad0` image instead:

```bash
uv run python scripts/build_and_flash_firmware.py --variant band-bench-ad0 \
    --port COM3 --clean --monitor
```

`config/hardware.yaml` declares both addresses in `imu_config.allowed_i2c_addrs`
and `tools/check_contract.py` verifies that a firmware build profile exists for
each one. The boot log must print `SYNAPSE_ID` **and** the I²C line showing
`0x69 answers (ICM-20948)`; a `0x68` boot log on an AD0-high breakout means the
wrong image was flashed. Every later check (T03, T04) compares the image with
`bringup.firmware.build_variant`, which reads `SYNAPSE_BUILD_VARIANT`: set
`SYNAPSE_BUILD_VARIANT=band-bench-ad0` in the shell for this unit (no tracked file is edited). The address is wiring, not calibration: it is not part
of the per-unit NVS record.

## ECG noise and gain (T14, T15)

Noise: short RA, LA and RL together; the 30 µV bound is about 40 ADC counts at the nominal gain. It is an estimate from the
AD8232 input noise plus margin for the ESP32 ADC.

**AD8232 gain calibration (per-rig).** Generic clones' gain is set by
their instrumentation resistors, not by `hardware.yaml`'s `gain: 1100.0`
nominal value. Set the generator to **1 Vpp 10 Hz** and feed it through the
**1000:1 divider** (1 % resistors) so that **1 mVpp reaches the electrodes**
— 1 mVpp *at the electrodes*, not at the generator. Record three back-to-back
60 s ECG captures, then compute `gain_measured = (mV measured at the output) /
(mV applied)` for each:

```bash
mkdir -p data/calibration   # PowerShell: New-Item -ItemType Directory -Force data/calibration
uv run python scripts/g1_measure.py gain <capture1.xdf> <capture2.xdf> <capture3.xdf> \
    --verified-by "<verifier>" \
    --applied-mvpp 1 --configured-gain <gain-currently-in-use> \
    > data/calibration/gain.json
```

In Windows PowerShell 5.1, `>` writes UTF-16: end the command with
`| Out-File -Encoding utf8 data/calibration/gain.json` instead (`factory_calibrate.py`
reads UTF-8 with or without a BOM).

The three capture hashes and values are signed into `evidence/T15_*.json`;
a single capture reports FAIL because repeatability cannot be proven.

`--applied-mvpp 1` is the signal at the electrodes (1 mVpp); pass `1`, not
`1000`. `--configured-gain` is the gain the band is using *right now* (the
value of its current per-unit record, or the nominal 1100 before one exists).
**Write the measured value into the band's NVS**, never into `hardware.yaml`
or `SYNAPSE_ECG_GAIN`: redirect `scripts/g1_measure.py gain` to
`data/calibration/gain.json`, then pass that one file to
`scripts/factory_calibrate.py --gain-json` (§0b), which writes
`data/calibration/<serial>.json` and the NVS record on the device. The
firmware applies that record at boot, so no reflash is needed per unit.
`CONFIG_SYNAPSE_ECG_GAIN` and `ecg_config.gain` are only the factory default;
`ecg_config.gain_measured` in the manifest is documentation of the nominal
value. The µV scale of every ECG SNR claim hangs on this number, so it is
per-rig and recalibrated whenever a breakout is replaced. The generator is
connected **off the body only** (see *Safety*).
**Pass:** three consecutive runs agree within ±5 % (the 1 % divider and the
generator amplitude set the floor); a `gain_measured` more than ±15 % away from
the nominal 1100 is accepted but must be written down as "clone differs from
nominal", and one more than 2× away means a wrong Kconfig value or breakout.
**Proof:** the validator reads the device-config characteristic before the
recording and fails `flashed_config_matches_contract` if the pod's live gain,
rates, LED currents or battery capacity differ from the contract.

## Two-pod bench (T10)

G2's criterion #1 is **pod↔pod** alignment, not pod↔host. The second devkit
from the kit plus the ACC cross-correlation method make that measurable today,
for €0:

1. Wire the two devkits **rigidly coupled** to the same support (both boards
   on one block, or taped to the same rigid object). The method is
   cross-correlation of accelerometer streams: two pods moving as one body is
   the only configuration where `min_acc_correlation: 0.7` is physically
   attainable — pods on different body sites (head vs forearm) see different
   motion and will never correlate, whatever the clocks do.
2. Flash both with `band-bench`; they advertise as two `SYNAPSE-BAND` devices.
3. Record both pods **at the same time on the same PC**: both XDFs must carry the
   same host LSL clock, so two PCs cannot produce T10. One BLE adapter holds both
   links (a central can keep several connections). Run two validator processes,
   each bound to one pod by its address, the second started after the first is
   streaming (a connected pod stops advertising, so the second scan sees only the
   other one):

   ```powershell
   # shell 1
   $env:SYNAPSE_FOREARM_BLE = "<address of pod A>"
   uv run python scripts/validate_phase1_entry.py --live-hardware --manifest <bench manifest A> --config config/hardware_bringup.yaml --duration 2100
   # shell 2, once pod A streams
   $env:SYNAPSE_FOREARM_BLE = "<address of pod B>"
   uv run python scripts/validate_phase1_entry.py --live-hardware --manifest <bench manifest B> --config config/hardware_bringup.yaml --duration 2100
   ```

   Each XDF's streams carry their pod's serial in `source_id`, and the tool below
   refuses two files with the same one. **Never run on a board:** whether two
   LabRecorder instances on one PC each record only their own pod's streams is
   unverified; if one XDF holds both pods, stop and record with one LabRecorder
   selecting both pods' ACC streams instead. **T10 needs at least 30 minutes
   of overlap** — a shorter capture returns no residual, not a pass. Then
   compute the residual:

   ```bash
   uv run python scripts/bench_suite.py sync --pods pod_a.xdf pod_b.xdf
   ```

   The tool interpolates both ACC magnitudes on a 1 kHz grid, cross-correlates
   six windows across the overlap and writes **`residual_ms`** (not
   `sync.pod_pair_residual_ms`) with the observed correlation and the **worst**
   window lag (a median would hide a clock drifting out of tolerance at the
   end). A window below `min_acc_correlation: 0.7` returns **no residual**,
   never a zero. The 10 ms limit is not a literal: read it from
   `sync.tier_budgets.T0.max_residual_drift_ms` in `config/hardware.yaml`
   (10 ms today). **≤10 ms over ≥30 min PASSES** the sync precondition for the
   Cerelog order.
4. **No wire between the pods for T10.** The wired-sync line (GPIO 10; not GPIO 27, a flash pin
   on the N8R8) has a hub-side driver compiled into band-core, but
   *emitting* the pulse is a G2 feature (real head pod, second body site): leave
   GPIO 10 unconnected. (`PROCUREMENT.md` used to say to wire it: corrected in MVP-2.21.)

Attach the tool's `pod_pair_sync.json` (or `evidence/T10_*.json`) to the gate
report — `PROCUREMENT.md` treats the pod↔pod number, not pod↔host, as the
evidence for spending €350.
