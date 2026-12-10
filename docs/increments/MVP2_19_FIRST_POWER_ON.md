# MVP-2.19 — First power-on: faults visible and recoverable, Averyn on contract 2.3

**Status:** merged 2026-12-07 (SYNAPSE #117, Averyn #220); hardware verification (G1) still open.
No board, sensor, radio, phone or person was used. Everything below is **in source and on the host**; the
ESP-IDF-only files are guarded by source checks and compiled only by the `firmware-band` pipeline step
(this Windows host cannot run it: ~400 MB of free RAM).

## Why this increment

Reading every driver, the scheduler and `app_main` end to end for the first power-on found no stub: ECG
(ADC), PPG, IMU, INA219 and TMP117 all talk to hardware. The risk was not missing code but **accounting and
recovery**: a fault that nobody can see, or that nothing recovers from. Averyn, the consumer, was also two
contract versions behind and could not tell a modelled power from a measured one.

## Critical analysis (devices, architecture, test kit)

| Area | Finding | Decision |
|---|---|---|
| AD8232 on the ADC, polled at 500 Hz | Jitter of the sampling instant, one-shot reads, uncalibrated gain. | Fine for G1 (the gain is measured at §4a.2). A product needs an AFE with its own ADC (MAX30003 / ADS1292R class). Not now. |
| MAX30102 | Built for the finger; on the wrist in reflection with red/IR only, HR is at risk (G1 row 5). | Measure first. A product needs a green LED (MAX86141 / MAX30101 class). |
| ICM-20948 | EOL (last ship 30 Oct 2026). | Buy now (3 since MVP-2.21); the ICM-42688-P driver (FIFO + interrupt) is not mixed with these fixes (candidate: MVP-2.22). |
| INA219 | Right for the bench. | The product needs a fuel gauge (MAX17048 class). |
| Architecture | One polled task per sensor, CPU fixed at 240 MHz, no `esp_pm`: incompatible with the 5 mW G3 target. | FIFO + interrupt + batching + light sleep is its own increment, after the G1 measurements. |
| Security | Just Works, no bonding, unencrypted control point (PDR-02). | Accepted for the bench only. |
| Test kit | `PROCUREMENT.md` is adequate; the BLE dongle and the multimeter remain blocking. | Unchanged. |

## What changed

1. **A failed read leaves a hole in the sequence.** The loss accounting lives in the drivers (`take_lost`):
   the ECG now counts an ADC error (`ecg_ad8232.cpp`), and the IMU got the same mechanism
   (`imu_icm20948_take_lost`, wired in `synapse_sensors.c`). The scheduler is unchanged on purpose: counting
   there too would have doubled the PPG's own count. Before, an IMU bus error or an ECG ADC timeout vanished
   and the host spaced the next samples at the nominal period.
2. **IMU after a warm reset.** `imu_configure` selects bank 0 before `WHO_AM_I` (it lives in bank 0 only),
   and sends `DEVICE_RESET` only **after** `WHO_AM_I` confirmed an ICM-20948, because 0x68 is shared with
   other parts.
3. **I2C after a timeout.** `synapse_i2c.c` resets the controller (`i2c_master_bus_reset`, checked in the IDF
   source) after a timed-out transfer; a NACK does not reset it. Behavioural host test with an injectable
   failure. Not done: the lock wait is **not** given a timeout, because the holder's transfer is already
   bounded to 100 ms; and the 9-clock bus clear for a slave holding SDA low is not implemented.
4. **A sensor that stops answering is reported once** (50 failed reads in a row, and again when it answers).
   `sensor_health` on the wire keeps its documented meaning ("initialised"); changing it would be a contract
   2.4 and a new Averyn pin.
5. **Battery.** `CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED` (default off; on only in `sdkconfig.defaults.product`).
   Off, the band never reads the battery ADC and reports the battery as not available: a floating GPIO4 on a
   USB DevKit used to read as a plausible 3.0–4.4 V. On, 8 reads (was 64) and the mean over the successful
   ones (it used to divide by 64 whatever failed). Verified in the IDF source: `adc_oneshot_read` returns
   `ESP_ERR_TIMEOUT` when ADC1 is busy, so the ECG/battery collision was real; the bench images no longer
   take part in it.
6. **Boot order.** Signal quality is initialised before the sensor tasks exist (its processors also
   initialise themselves lazily from the sensor path, and an init after the start memset their state from
   another core).
7. **No reboot loops.** `ESP_ERROR_CHECK` removed from the signal-quality, acquisition and GPS UART init
   (a failure is logged and the module is off). The NVS ones in `app_main` stay: without NVS the band cannot
   boot sensibly.
8. **Task watchdog.** The main loop and every sensor task subscribe (30 s timeout, unchanged).
   `CONFIG_ESP_TASK_WDT_PANIC=y` only in the product image; the bench reports. No new Kconfig symbol:
   the IDF one already does the job. The pipeline now `grep`s the three resulting `sdkconfig` values.
9. **Averyn re-pin to 2.3, prepared** in a worktree off `origin/main` of the Averyn repository (branch
   `chore/synapse-contract-2-3`; its social work in progress is untouched). It is a separate pull request, and at
   the time of writing it is **not committed or pushed**. Besides the new hashes, Averyn now decodes
   raw-header `flags` bit 1 `power_is_model` and counts such frames per stream. The 2.2→2.3 checklist in
   `docs/contracts/AVERYN_INTERFACE.md` did not mention it: item 8 added.
10. **Docs.** `README.md` and `AGENTS.md` pointed at MVP-2.17 while STATUS said 2.18: two tests of
    `tests/test_docs_status_pointers.py` were already failing on `master` and are green again.
    `MVP2_18` called T08 an "impedance test" (it is RMSSD against the ECG). The IMU Kconfig help called the
    poll rate an "ODR". `compliance/EXTERNAL_DEPENDENCIES.md` said Averyn's side was not pinned at all.

## Proven / not proven

- **Run on the host and green:** the I2C bus tests (the two new ones skipped on the first run because the OS
  policy blocked the freshly built DLL, and passed on the second: a skip is not a pass, see `AGENTS.md`), the source guards
  (`tests/test_firmware_mvp2_19_first_power_on.py`; 5 of the 12 fail without the fixes, checked by
  reverting three files), the gcc probe on the host-gate sources.
- **Not compiled, not run:** every ESP-IDF-only file touched (the drivers, the scheduler, `app_main`,
  `synapse_power.c`, the GPS driver). Only the server's `firmware-band` step compiles them.
- **Not on a board:** none of the behaviours above. `FIRST_HARDWARE_DAY.md` §3.9 lists what to look for.

## Debt declared

- ADC1 collision and the 30 s watchdog timeout: unmeasured.
- `CONFIG_ESP_TASK_WDT_PANIC=y` in the product image also applies to the idle-task checks that were already
  on (`CHECK_IDLE_TASK_CPU0/1`): a starvation of an idle task, never observed because nothing has run, used to
  print a report and now reboots the product, possibly in a loop. Flash the product image on a bench with the
  serial log open before it goes anywhere else.
- ~~9-clock I2C bus clear: absent.~~ Wrong, withdrawn in MVP-2.20: `i2c_master_bus_reset()` already runs it.
- Averyn: the model flag stops at its shared module; its backend summary, API and web view do not show it.
- Averyn: the new 2.3 sections of the consumer vectors are vendored and hashed but not replayed.
- Left out on purpose: OTA confirmation window (the image is confirmed at the first check after 30 s), the
  the NimBLE init order (fixed in MVP-2.21), TEMP/GPS on BLE, bonding, the OTA transport, RR.
- No cross-repository check exists: the two repositories can drift apart again.
