# External dependencies of the first product

This repository builds the sensing/firmware/data layer. It is **not** the
product application: accounts, consent as system of record, authorisation and
the user-facing views live in the separate **Averyn** repository (see
`backend/README.md:4-6` and `docs/contracts/AVERYN_INTERFACE.md:3-16`).

## What is pinned here

- Every wire contract Averyn consumes is generated from `config/hardware.yaml`
  and checked by `tools/check_interfaces.py` and
  `tests/test_consumer_v2_parity.py`: `contracts/gatt_v2.json`,
  `contracts/raw_frame_v1.json`, the golden vectors and the FIT developer
  fields. The retired `contracts/gatt_v1.json` is pinned byte-for-byte because
  Averyn imports it by SHA-256.
- `tests/test_docs_interface.py` fails when the interface document disagrees
  with the code (for example if it claims Averyn calls the local Data Plane).
- The consent split is explicit: the band never knows consent scopes; Averyn
  masks the feature frame before publishing it, and raw signals require the
  `raw_signals` scope (`docs/contracts/AVERYN_INTERFACE.md:52-59`).

## What is NOT pinned yet

- **Averyn's commit is not pinned here, and no check spans both repositories.**
  The pin runs the other way: Averyn vendors this repository's `contracts/` files
  and pins them by sha256 (`docs/integrations/synapse.md` and
  `SynapseContractPinTest` in the Averyn repository). It followed contract 2.2
  while this repository was at 2.3 until the 2.3 re-pin (MVP-2.19, a separate pull
  request in the Averyn repository, to be merged the same day as this one). Nothing
  here fails when the two drift apart again. Before a design freeze, record the exact
  Averyn release/commit used for the first integrated prototype in this file,
  together with the commit that last passed `tools/check_interfaces.py` on both sides.
- The phone/radio path is **manual and outside the CI gate** (`AGENTS.md`).
  `scripts/virtual_band.py` and `check_phone_capture.py pull` are run by a
  person; their pure cores are tested in the suite. A green gate here is not
  evidence that the Averyn app and a real band interoperate.

## Decision required before the product image is fieldable

Either (a) pin the Averyn commit and add a cross-repository contract check for
consent masking, FIT import and the raw-signal scope, or (b) implement a
minimal in-repository app for the first prototype. Option (a) is recommended:
the contract already exists here, and duplicating the consumer app would split
the system of record.
