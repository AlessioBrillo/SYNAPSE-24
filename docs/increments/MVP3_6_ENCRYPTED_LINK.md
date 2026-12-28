# MVP-3.6 — The encrypted link

**Status: firmware, contract 2.6 and PC tools done. Compiled and host-tested; nothing ran on a radio. Averyn follows with its re-pin.**

## Why

Until now whoever connected first received the ECG, the pulse and the motion of the person wearing the band (PDR-10). That blocks anyone
but the maintainer from wearing it. The owner chose (2026-12-27, 2026-12-28) to close it now and to try it on `band-sim`, where no
person's data is on the air.

## What changed

| # | Rule | Where |
|---|---|---|
| E1 | Every read, write and subscription of the consumer and the research service needs an encrypted link. Heart rate, battery and device information stay open, so any app can use the band as a strap | `synapse_link_security.h`, `ble_gatt_server.c`, `ble_research_service.c` |
| E2 | LE Secure Connections only, Just Works, keys kept in NVS. A legacy pairing is refused: its key can be computed by whoever hears it | `sdkconfig.defaults` |
| E3 | A band with no place left refuses a new phone. NimBLE's own handler would forget the oldest one, so a stranger could push the owner out. One place in the product image, three on the bench (the PC and a phone or two) | `store_status()` |
| E4 | BOOT held for 5 s with the band running forgets every phone and restarts. Not at power-on: there the same button starts the flash downloader | `app_main.c` |
| E5 | Subscriptions are not stored with the keys. Restored ones would start the streams before the app listens, and after a consent was withdrawn | `store_write()`, `store_delete()` |
| E6 | The PC tools and the SDK pair by themselves after connecting | `pair_link()` in `synapse_device/transport.py` |
| E7 | `CONFIG_SYNAPSE_BLE_ENCRYPTION` can be turned off on a bench image, to tell a pairing fault from a radio fault. A product image cannot | `config/Kconfig` |

**Contract 2.6** adds `link_security`; no byte layout moved. **Averyn must re-pin and pair**: `docs/contracts/AVERYN_INTERFACE.md`.

Two things differ from the first idea. `CONFIG_BT_NIMBLE_MAX_CCCDS` did not have to grow, because of E5. The raw service stays out of the
product image: encryption makes it possible there, and opening it is a separate decision.

## Proven / not proven

- Host only: every characteristic of the compiled raw service table asks for encryption, the BOOT logic fires once per press, and the PC
  helper pairs before anything else. The consumer table and the key store are checked in the source, not executed.
- Read in the NimBLE source of ESP-IDF v5.5.5, not observed: the refusal when the store is full, the wildcard delete, the restored keys.
- Reported by the Averyn session, not checked here: Averyn and a virtual band with these rules pair once and reconnect encrypted on an
  Android 14 emulator. After the band's keys were cleared, each connection stalled for about 33 s until Android dropped its old key.
- Not proven: everything that needs a radio. `FIRST_HARDWARE_DAY.md` §2c, steps 3 to 6.

## Gate

Windows host, 2026-12-28. This is the local equivalent, not a server run: the Woodpecker server does not start for this repository.

- Suite in blocks, MIT-BIH and Sleep-EDF baselines included: **2027 passed, 21 skipped** (TensorFlow, real dataset downloads, one
  unwritten test, Windows paths), coverage 85.3 %. One block ran out of time on the loaded PC and passed when split.
- SDK: 74 passed, 88 %. Onboarding scripts: 188 passed, 80.2 % (the limit is 80).
- Host C gate, 15 modules: 245 passed, **0 skipped**; parser group: 9 passed, 0 skipped.
- ruff, mypy, contract, interface and baseline checks, the dry run: green.
- **All eight firmware profiles compile** (ESP-IDF v5.5.5) with their configuration regenerated; one place for a phone in
  `band-product`, three in the others.
- `check_averyn_pin.py` reports two files in drift (`gatt_v2.json` and its vectors), as it must until Averyn re-pins to 2.6.

## Debt carried

- PDR-02: Just Works does not prove who is pairing. A product needs a code on the band or another channel.
- The keys are in plain flash: whoever holds the band can read them.
- After an image with a different GATT table, a paired phone may use its cached copy of the old one: forget the band and pair again.
- A serial terminal that holds DTR alone keeps BOOT low: after 5 s the band forgets the phones. The project's tools do not do it.
- What MVP-3.5 carries, minus the CCCD limit.

## Next step

Averyn: re-pin to 2.6, pair at the first consent. The owner: order the board and follow `FIRST_HARDWARE_DAY.md` §2c.
