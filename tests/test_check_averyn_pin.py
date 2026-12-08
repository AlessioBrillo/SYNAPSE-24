"""The cross-repository drift check, run against a fake Averyn tree (the gate has no real one)."""

from __future__ import annotations

from pathlib import Path

from scripts import check_averyn_pin as pin


def _fake_averyn(root: Path) -> Path:
    vendored = root / pin.VENDORED_DIR
    vendored.mkdir(parents=True)
    for name, source in pin.FILES.items():
        (vendored / name).write_bytes((pin.CONTRACTS / source).read_bytes())
    return vendored


def test_identical_copies_pass(tmp_path: Path) -> None:
    _fake_averyn(tmp_path)
    assert pin.main([str(tmp_path)]) == 0


def test_a_changed_a_missing_and_an_unmapped_file_are_reported(tmp_path: Path) -> None:
    vendored = _fake_averyn(tmp_path)
    (vendored / "gatt_v2.json").write_text("{}", encoding="utf-8")
    (vendored / "session_60s.synapse.bin").unlink()
    (vendored / "new_contract.json").write_text("{}", encoding="utf-8")
    assert [line.split(":")[0] for line in pin.drift(tmp_path)] == [
        "gatt_v2.json",
        "session_60s.synapse.bin",
        "new_contract.json",
    ]
    assert pin.main([str(tmp_path)]) == 1


def test_a_missing_argument_is_a_usage_error() -> None:
    assert pin.main([]) == 2
