"""validate_baseline.py fails closed (non-zero exit) on missing/unverified datasets.

Refuses to score empty/partial data instead of reporting a misleading
0.0 accuracy. See READINESS_GATE.md "Known failures on the dev host".
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "validate_baseline.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("validate_baseline_failclosed", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["validate_baseline_failclosed"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def baseline_module():
    return _load_module()


def test_require_verified_datasets_raises_on_missing_wesad(baseline_module, tmp_path):
    """An empty data dir must raise DatasetIntegrityError for 'wesad'."""
    empty = tmp_path / "data"
    empty.mkdir()
    with pytest.raises(baseline_module.DatasetIntegrityError, match="wesad"):
        baseline_module.require_verified_datasets(empty, ["wesad"])


def test_require_verified_datasets_passes_when_all_present(baseline_module, tmp_path, monkeypatch):
    """All-present datasets do not raise."""
    module = baseline_module
    # require_verified_datasets imports verify_all_datasets lazily from
    # scripts.download_datasets, so patch the name it resolves at call time.
    import scripts.download_datasets as dd  # noqa: PLC0415

    orig = dd.verify_all_datasets
    dd.verify_all_datasets = lambda _: {"wesad": True, "mitbih": True, "sleep_edf": True}
    try:
        module.require_verified_datasets(tmp_path / "data", ["wesad", "mitbih", "sleep_edf"])
    finally:
        dd.verify_all_datasets = orig


def test_main_returns_nonzero_on_missing_wesad(baseline_module, tmp_path, monkeypatch):
    """main() returns exit code 2 (not 0) when WESAD is missing."""
    module = baseline_module
    empty = tmp_path / "data"
    empty.mkdir()

    old_argv = sys.argv
    sys.argv = ["validate_baseline.py", "--data-dir", str(empty), "--dataset", "wesad"]
    try:
        rc = module.main()
    finally:
        sys.argv = old_argv

    assert rc == 2


def test_main_returns_zero_when_integrity_ok(baseline_module, monkeypatch):
    """main() returns 0 when integrity passes and a real dataset validates.

    Uses MIT-BIH, which is present in the repo and already passes the Phase 0
    gate. This asserts the integrity-ok path does not hit the exit-code-2
    fail-closed branch.
    """
    module = baseline_module
    import scripts.download_datasets as dd  # noqa: PLC0415

    orig = dd.verify_all_datasets
    dd.verify_all_datasets = lambda _: {"wesad": True, "mitbih": True, "sleep_edf": True}
    try:
        old_argv = sys.argv
        sys.argv = ["validate_baseline.py", "--data-dir", "data", "--dataset", "mitbih"]
        try:
            rc = module.main()
        finally:
            sys.argv = old_argv
        assert rc == 0
    finally:
        dd.verify_all_datasets = orig


# --- --verify-data preflight ----------------------------------------------------------------


def _run_verify_data(module, *argv):
    old_argv = sys.argv
    sys.argv = ["validate_baseline.py", "--verify-data", *argv]
    try:
        return module.main()
    finally:
        sys.argv = old_argv


def test_verify_data_returns_zero_and_prints_paths_when_verified(
    baseline_module, monkeypatch, capsys
):
    module = baseline_module
    seen = {}
    monkeypatch.setattr(
        module,
        "require_verified_datasets",
        lambda data_dir, datasets: seen.update(data_dir=data_dir, datasets=datasets),
    )
    # Preflight must not score or write anything.
    monkeypatch.setattr(module, "_run_dataset_validation", lambda *_: pytest.fail("must not score"))
    monkeypatch.setattr(module, "_save_reports", lambda *_: pytest.fail("must not write"))

    assert _run_verify_data(module, "--dataset", "wesad", "--data-dir", "data") == 0
    assert seen["datasets"] == ["wesad"]
    assert seen["data_dir"] == Path("data")
    out = capsys.readouterr().out
    assert "Requested datasets: wesad" in out
    assert "S2.pkl" in out  # expected WESAD local path from download_datasets.py
    assert "checksum_pinned=YES" in out
    assert "no scoring performed" in out


def test_verify_data_returns_two_with_actionable_message_when_missing(
    baseline_module, monkeypatch, capsys
):
    module = baseline_module

    def missing(_data_dir, datasets):
        raise module.DatasetIntegrityError(
            "Dataset integrity failed for: "
            + ", ".join(datasets)
            + ". Run `uv run python scripts/download_datasets.py --datasets "
            + ", ".join(datasets)
            + "` first. Refusing to score unverified input."
        )

    import scripts.download_datasets as dd  # noqa: PLC0415

    monkeypatch.setattr(module, "require_verified_datasets", missing)
    monkeypatch.setattr(dd, "verify_all_datasets", lambda _: {"wesad": False})

    assert _run_verify_data(module, "--dataset", "wesad", "--data-dir", "data") == 2
    captured = capsys.readouterr()
    assert "Requested datasets: wesad" in captured.out
    assert "Dataset integrity failed for: wesad" in captured.err
    assert "download_datasets.py --datasets wesad" in captured.err
    assert "Refusing to score unverified input." in captured.err


def test_documented_command_refuses_missing_data_with_exit_two(tmp_path):
    """Run as a script, as documented: it crashed on `import scripts` (exit 1), issue #45."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--verify-data", "--dataset", "all"]
        + ["--data-dir", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "Refusing to score unverified input" in result.stderr
