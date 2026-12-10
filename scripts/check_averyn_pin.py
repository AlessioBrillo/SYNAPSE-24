"""Compare the contract files vendored in Averyn with the ones of this repository.

Manual, not a gate step: the pipeline does not have the Averyn checkout. Run it before a merge that
touches ``contracts/`` and after an Averyn re-pin::

    python scripts/check_averyn_pin.py ../Averyn
"""

from __future__ import annotations

import sys
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
VENDORED_DIR = Path("shared/sensors/src/jvmTest/resources/synapse")
# Averyn's file name -> path under contracts/
FILES = {
    "gatt_v1.json": "gatt_v1.json",
    "gatt_v2.json": "gatt_v2.json",
    "raw_frame_v1.json": "raw_frame_v1.json",
    "consumer_v2_vectors.json": "vectors/consumer_v2.json",
    "raw_frame_vectors_v1.json": "vectors/raw_frame_v1.json",
    "band_scenarios_v1.json": "fixtures/band_scenarios_v1.json",
    "session_60s.expected.json": "fixtures/session_60s.expected.json",
    "session_60s.synapse.bin": "fixtures/session_60s.synapse.bin",
    "session_60s.synapse-raw.bin": "fixtures/session_60s.synapse-raw.bin",
}
# Averyn's backend keeps its own copy of the sidecar session (it replays it server-side).
BACKEND_DIR = Path("backend/src/test/resources/synapse")
BACKEND_FILES = {name: source for name, source in FILES.items() if name.startswith("session_60s.")}


def _content(path: Path) -> bytes:
    data = path.read_bytes()
    # A Windows checkout may hold CRLF text; the binaries are compared byte for byte.
    return data.replace(b"\r\n", b"\n") if path.suffix == ".json" else data


def drift(averyn: Path, contracts: Path = CONTRACTS) -> list[str]:
    """One line per vendored file that is missing, different or unknown to this script."""
    problems = []
    for where, files in ((VENDORED_DIR, FILES), (BACKEND_DIR, BACKEND_FILES)):
        vendored = averyn / where
        for name, source in files.items():
            copy = vendored / name
            if not copy.is_file():
                problems.append(f"{where.as_posix()}/{name}: missing in Averyn")
            elif _content(copy) != _content(contracts / source):
                problems.append(f"{where.as_posix()}/{name}: differs from contracts/{source}")
        if vendored.is_dir():
            problems += [
                f"{where.as_posix()}/{p.name}: vendored but not mapped here"
                for p in sorted(vendored.iterdir())
                if p.name not in files
            ]
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: check_averyn_pin.py <averyn-checkout>")
        return 2
    problems = drift(Path(args[0]))
    for line in problems:
        print(f"DRIFT {line}")
    if not problems:
        print(f"AVERYN PIN OK: {len(FILES) + len(BACKEND_FILES)} files match")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
