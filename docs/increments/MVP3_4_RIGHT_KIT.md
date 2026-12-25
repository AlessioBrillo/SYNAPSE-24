# MVP-3.4 — The right kit, and a test that measures what it says

**Status: software and documents done. Nothing here ran on a board, a chip or a phone.**

## Why

A fifth audit followed the real path (power, sensors, `band-kit2`, radio, PC, Averyn, report). The registers of the Kit 2.0
drivers held up on reading. What was wrong sat **between** the parts: supply, wiring, radio buffer, method, preparation.

## What was wrong, and what changed

| # | Defect | Evidence | Change |
|---|---|---|---|
| D1 | The green LED of the MAX30101 needs 4.5–5.5 V; the wiring gave 3.3 V to everything, and the factory test reads registers, not light | MAX30101 datasheet and SparkFun schematic v12 (read 2026-12-25), `BRINGUP_SOP.md` §0 | The board to buy is named (SparkFun SEN-16474, 5 V step-up on board); the light is checked by eye and with a finger |
| D2 | The CS pin of the ICM-42688-P was not in the wiring: low means SPI, and nothing answers at 0x68 | TDK datasheet DS-000347 rev. 1.2, table 9 | CS to 3V3 in the wiring; the symptom is in Troubleshooting |
| D3 | A stream kept 128 samples (0.26 s of ECG) while the link is declared lost only after 4 s: a stall in between lost data and failed T13 and the soak on a healthy kit | Host C test | Every stream keeps 5 s |
| D3b | After a full buffer one frame could span the hole: the samples after it got a time that was too early, and `dropped` travelled on a frame sent long before the hole (6 s, in the test) | Host C test | A frame ends at the hole, and the next one carries the count |
| D4 | T07 compared the band with the strap's mean of **another** recording | `BRINGUP_SOP.md` §3 | One recording; the command asks for the strap's mean over the same minutes, without showing the band's figure |
| D5 | `bench_suite.py` held back all output: six hours of silence in a soak, and no way to ask a question | `capture_output=True` | Lines are shown as they come, and kept in the evidence as before |
| D6 | Averyn connects to the band only after a satellite fix within 50 m: seated indoors it can store nothing | Averyn `TrackingService.kt`, `FirstFix.kt` | The guides send that recording outdoors |
| D7 | The phone was listed as owned and free; server, account and consents were not mentioned | `FIRST_HARDWARE_DAY.md` | Phone in the shopping list; §2b prepares Averyn with the strap alone |

D3b was not in the plan: it was found while changing the same lines. No contract file changed: **Averyn needs no re-pin**.

## Decisions (owner, 2026-12-25)

SEN-16474; CS by wiring only; five seconds in internal RAM (not minutes in PSRAM, which would change what a reconnect means in the
contract); the reference asked at the end; Averyn's code stays frozen until the prototype; the kit and the phone are still to be bought.

## Proven / not proven

- Proven on the host only: D3, D3b, D4 and D5, by tests that failed before (`tests/test_research_service_host.py`,
  `tests/test_strap_reference_mvp3_4.py`).
- Not proven: how long a real radio stalls (the stack's own buffers, about 2 s, are an estimate from the source), the RAM left on a
  board, the light of the green LED, any step of §2b (read in Averyn's code and documents, not run).
- Not read in this audit: OTA, FIT, triage and training, the planned pods, the backend, iOS.

## Gate

Windows host, 2026-12-25. This is the local equivalent, not a server run: the Woodpecker server does not start for this repository.

- Suite in fourteen blocks, plus the MIT-BIH baseline over 48 records on its own: **2000 passed, 21 skipped** (TensorFlow, real WESAD
  and MIT-BIH downloads, one unwritten test, Windows paths), coverage 85.3 %. SDK: 70 passed, 89 %. Onboarding scripts: 188 passed,
  80.1 % (the limit is 80).
- All of it was run again on the final code before the merge. Only documents changed after that, and the tests that read them were repeated.
- Host C gate: 238 passed, **0 skipped**; parser group: 9 passed, 0 skipped.
- ruff, mypy, contract, interface and baseline checks, the dry run and the Averyn pin (12 files): green.
- **All seven firmware profiles compile** (ESP-IDF v5.5.5), on their existing build directories, not clean ones as in CI. Static RAM of
  `band-kit2`: 142,768 bytes of `.bss`, 24,464 more than before.
- The question of `heart-rate` was rehearsed through the real `bench_suite.py` with a stand-in validator, in a real Windows
  console (ConPTY) driven by a script: a wrong answer is asked again, Backspace works, the right value reaches the evidence.

## Debt carried

- A real disconnection is still a counted loss; the unused PSRAM could cover minutes of it. Decide on the bench's figures.
- Averyn refuses raw files over 48 MiB, about 5.4 hours: a whole night cannot be uploaded.
- What MVP-3.3 carries: encryption (PDR-10), automatic analysis from Averyn (L3), the PPG quality score, the stress classifier (#124).

## Next step

Order the kit and the phone from `docs/hardware/PROCUREMENT.md`. While waiting, §2b of `docs/hardware/FIRST_HARDWARE_DAY.md`.
Then time A (without the ECG board) and time B, §3 of the same guide.
