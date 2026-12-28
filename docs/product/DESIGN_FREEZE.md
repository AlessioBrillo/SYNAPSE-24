# Design freeze decision — first product firmware image

**Decision date:** 2026-11-29. **Owner:** maintainer (Alessio Brillo).
**Status:** **FROZEN: NO — firmware design cannot be frozen yet.**

## Intended use

SYNAPSE-24 is a **wellness / research platform**. It makes **no medical
claims**, has no regulatory clearance, and must not be used for diagnosis or
clinical decisions (see [`../../compliance/COMPLIANCE.md`](../../compliance/COMPLIANCE.md)).
Changing this position requires counsel *before* any design freeze, because it
changes every decision below.

## Blocking gates

| Gate | What it proves | State | Effect on the freeze |
|---|---|---|---|
| **G1 — smoke kit (hardware)** | The real ECG/PPG/IMU/INA219 band streams over BLE into a valid XDF: zero drops, measured gain, measured INA219 current, flashed config matches the contract, one 6-hour soak | ⛔ OPEN — no board, sensor, radio or phone has run | **BLOCKING.** Firmware design cannot be frozen before G1 is closed on measured hardware evidence. |
| **G3 — system power target (5 mW)** | The 24/7 Tier-0 system budget is met by a measurement. **MVP-3.0 (D5): this is a requirement of a future SoC, not of the ESP32-S3 kit**, which streams raw at 150–600 mW (the kit estimate 250–425 mW is a model, not measured) | ⛔ NOT STARTED | **Not on the critical path of the kit.** The kit's own gate is the measured INA219 envelope (T09/T11). A *product* firmware freeze still needs a measured power number. |

**Explicit decision:** firmware design **cannot be frozen before G1** (measured on hardware) **and a measured system power number** (G3 now belongs to the future SoC, see PDR-09).
A green host gate is software evidence, not a hardware or power measurement.
Rows PDR-07 and PDR-08 are additionally deferred to G2: they must be closed
before any G2-dependent firmware feature is frozen, even if G1/G3 are green.
The authoritative engineering state is
[`../hardware/STATUS.md`](../hardware/STATUS.md).

## Product decision register (copied from `DECISIONS.md`)

Owner and decision date are recorded per row; the acceptance criterion is the
trigger that must be demonstrably true before that row can be called closed.

| ID | Risk | Decision / acceptance criterion | Owner | Date (recorded) | Status |
|---|---|---|---|---|---|
| PDR-01 | MVP-2.14 added a signed verification/rollback chain (explicit confirmation, 3-strike rollback, Ed25519 bundle check), but **remote transfer is still a stub** and `band-product` compiles `FEATURE_OTA=n` | Before any field trial: (a) an independent cryptographic review of the mbedTLS-bignum Ed25519 verifier, (b) a tamper/rollback test on a real board, (c) remote transfer over a bonded link, (d) offline production signing key | maintainer | 2026-11-29 | **Open — verification chain only** |
| PDR-02 | BLE Just Works, keys stored since MVP-3.6 | Decide pairing model (bonded LE Secure Connections with display/QR confirmation, or dedicated provisioning) before product build; accepted on the bench only | maintainer | 2026-11-29 | **Open** |
| PDR-03 | ICM-20948 EOL; MAX30102 has no second source; register-level values live in the contract | Define a sensor-abstraction boundary (logical rates/units at the contract, part registers in a driver profile) and qualify one alternative AFE + one IMU | maintainer | 2026-11-29 | **Open** |
| PDR-04 | Bench: LiPo → 3.3 V buck-boost → devkit 3V3, charged off-board; battery % from a divider (product image only) and a per-unit capacity; no on-board charger, fuel gauge, power-path or input protection | Proto-0 hardware spike: PMIC + fuel gauge, input series resistance/ESD, power-path, charging off-body; measure before freezing the enclosure (depends on G3) | maintainer | 2026-11-29 | **Open** |
| PDR-05 | No requirements-to-test traceability matrix, no risk file, no controlled release | Open a requirements register with IDs linked to G1 test IDs and CI gates; counsel review if a medical purpose is chosen | maintainer | 2026-11-29 | **Open** |
| PDR-06 | Product image disables provisioning and OTA; factory mode is off | Decide whether ownership binding happens in the app layer or the band; do not enable factory mode in a product image | maintainer | 2026-11-29 | **Open** |
| PDR-09 | MVP-3.0 sensor set (MAX30001, MAX30101, ICM-42688-P, no magnetometer), one pod, G3 moved to a future SoC | Order from `PROCUREMENT.md` "Kit 2.0"; first bench day of `docs/hardware/FIRST_HARDWARE_DAY.md` | maintainer | 2026-12-22 | **Implemented (`band-kit2`), not run on a chip** |
| PDR-10 | Raw, feature and status notifications: encrypted link required since MVP-3.6 (contract 2.6), not run on a radio, Averyn to follow | An encrypted link required on each of them in firmware, Averyn and PC tools, with the pairing model of PDR-02; **blocks anyone but the maintainer wearing the band** | maintainer | after the first bench day | **Open** |
| PDR-07 | `cerelog_eeg.py` impedance check is fail-open at line 312 | Close it when the Cerelog is on the bench (G2), with a measured impedance threshold and a test that fails on an unreadable channel | maintainer | 2026-11-29 | **Open — deferred to G2** |
| PDR-08 | `in_ear_satellite` has no real sample source; synthetic in-ear samples are refused unless explicitly a rehearsal | Define the AFE part, the stream contract and the host transport before ordering hardware; the rehearsal flag must never appear in a live run | maintainer | 2026-11-29 | **Open — deferred to G2** |

## What remains deliberately undecided

- PCB placement, enclosure and mechanical design — after G1 numbers exist.
- Certification scope and notch positions — after the intended-use decision.
- Any clinical claim or performance target beyond the research/wellness position.

## How the freeze becomes possible

1. Close G1 on the bench with the evidence in
   [`../testing/G1_TEST_MATRIX.md`](../testing/G1_TEST_MATRIX.md).
2. Close G3 with a measured system power number (not the kit model).
3. Resolve PDR-01…PDR-06 with the acceptance criteria above; defer PDR-07/08
   explicitly to G2 rather than claiming they are closed.
4. Revisit this file and `DECISIONS.md` with the date the freeze is actually
   granted. Until then, any "product-ready" claim is false.
