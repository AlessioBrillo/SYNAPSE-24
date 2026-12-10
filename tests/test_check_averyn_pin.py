"""The cross-repository drift check, run against a fake Averyn tree (the gate has no real one)."""

from __future__ import annotations

from pathlib import Path

from scripts import check_averyn_pin as pin


def _fake_averyn(root: Path) -> Path:
    for where, files in ((pin.VENDORED_DIR, pin.FILES), (pin.BACKEND_DIR, pin.BACKEND_FILES)):
        (root / where).mkdir(parents=True)
        for name, source in files.items():
            (root / where / name).write_bytes((pin.CONTRACTS / source).read_bytes())
    return root / pin.VENDORED_DIR


def test_identical_copies_pass(tmp_path: Path) -> None:
    _fake_averyn(tmp_path)
    assert pin.main([str(tmp_path)]) == 0


def test_a_changed_a_missing_and_an_unmapped_file_are_reported(tmp_path: Path) -> None:
    vendored = _fake_averyn(tmp_path)
    (vendored / "gatt_v2.json").write_text("{}", encoding="utf-8")
    (vendored / "session_60s.synapse.bin").unlink()
    (vendored / "new_contract.json").write_text("{}", encoding="utf-8")
    shared = pin.VENDORED_DIR.as_posix()
    assert [line.split(":")[0] for line in pin.drift(tmp_path)] == [
        f"{shared}/gatt_v2.json",
        f"{shared}/session_60s.synapse.bin",
        f"{shared}/new_contract.json",
    ]
    assert pin.main([str(tmp_path)]) == 1


def test_the_backend_copy_of_the_session_is_checked_too(tmp_path: Path) -> None:
    _fake_averyn(tmp_path)
    (tmp_path / pin.BACKEND_DIR / "session_60s.synapse-raw.bin").write_bytes(b"stale")
    stale = f"{pin.BACKEND_DIR.as_posix()}/session_60s.synapse-raw.bin"
    assert pin.drift(tmp_path) == [
        f"{stale}: differs from contracts/fixtures/session_60s.synapse-raw.bin"
    ]


def test_a_missing_argument_is_a_usage_error() -> None:
    assert pin.main([]) == 2
