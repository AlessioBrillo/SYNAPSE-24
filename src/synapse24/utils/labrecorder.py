"""LabRecorderCLI harness: continuous XDF recording without reinventing it.

The dataset is the project's asset, and the recorder is the one component
where "reinvent it ourselves" is strictly negative value: LabRecorder/libRAISE
is the ecosystem standard, streams incrementally (a 6-hour soak must not sit
in memory), survives crashes, and writes XDF that MNE, pyxdf and every LSL
tool already read. This module does the three things the SOP needs:

* **find** the CLI (env-var override, then the usual install locations),
* **select** the streams to record by name and source id,
* **spawn/stop** it as a context manager, so a failure to start is an error
  with a recovery hint and never a silent "recorded nothing".

Post-hoc integrity (zero dropped samples, monotonic timestamps) stays with
``synapse24.utils.validate_xdf`` — the recorder is trusted for *writing*,
never for *proving*.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

__all__ = [
    "CLI_ENV_VAR",
    "LabRecorderError",
    "LabRecorderNotFoundError",
    "find_labrecorder_cli",
    "record_session",
    "sha256_of",
    "stream_query",
    "write_session_metadata",
]

CLI_ENV_VAR = "SYNAPSE_LABRECORDER_CLI"

# Where the CLI installs itself, per platform. An env var wins over all of
# these so a CI runner or a portable checkout can point anywhere.
_CANDIDATE_PATHS = (
    Path("C:/Program Files/LabRecorder/LabRecorderCLI.exe"),
    Path("C:/Program Files (x86)/LabRecorder/LabRecorderCLI.exe"),
    Path("/usr/local/bin/LabRecorderCLI"),
    Path("/usr/bin/LabRecorderCLI"),
    Path("/opt/homebrew/bin/LabRecorderCLI"),
)


class LabRecorderError(RuntimeError):
    """Base error for recorder problems; carries a recovery hint."""

    recovery_hint = "See docs/hardware/BRINGUP_SOP.md."


class LabRecorderNotFoundError(LabRecorderError):
    """The CLI could not be located."""

    recovery_hint = (
        f"Install LabRecorder (https://github.com/labstreaminglayer/App-LabRecorder) "
        f"and set {CLI_ENV_VAR} to the LabRecorderCLI executable, or record with any "
        f"LSL recorder that writes XDF and validate the file with "
        f"synapse24.utils.validate_xdf."
    )


def find_labrecorder_cli() -> Path | None:
    """Locate the LabRecorderCLI executable, or None if absent."""
    override = os.environ.get(CLI_ENV_VAR)
    if override:
        path = Path(override)
        return path if path.exists() else None

    on_path = shutil.which("LabRecorderCLI") or shutil.which("LabRecorderCLI.exe")
    if on_path:
        return Path(on_path)

    for candidate in _CANDIDATE_PATHS:
        if candidate.exists():
            return candidate
    return None


def stream_query(spec: dict[str, Any]) -> str:
    """The LSL predicate that selects one stream: ``name``, and ``source_id`` when it is known."""
    query = f"name='{spec['name']}'"
    if spec.get("source_id"):
        query += f" and source_id='{spec['source_id']}'"
    return query


def write_session_metadata(path: Path, metadata: dict[str, Any]) -> None:
    """Write the provenance manifest that travels with the recording."""
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, indent=2, default=str), encoding="utf-8")


def sha256_of(path: Path) -> str:
    """Hex SHA-256 of a file, chunked (a 6-hour soak writes gigabytes)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class RecordedSession:
    """Handle to a running recording."""

    process: subprocess.Popen
    xdf_path: Path

    def wait_ready(self, timeout_s: float = 60.0, ready: Callable[[], bool] | None = None) -> None:
        """Return once the recorder runs and ``ready()`` holds (its inlets are open).

        LabRecorderCLI has no handshake, but the outlets know when somebody listens to them. Without
        ``ready`` the only proof is a process still alive after the whole window.

        Raises:
            LabRecorderError: the process exited, or ``ready()`` never held.
        """
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            code = self.process.poll()
            if code is not None:
                raise LabRecorderError(
                    f"LabRecorderCLI exited during startup (code {code}); no continuous XDF will "
                    f"be written. Its output is in {self.xdf_path.with_suffix('.log')}"
                )
            if ready is not None and ready():
                return
            time.sleep(0.1)
        if ready is not None:
            raise LabRecorderError(
                f"LabRecorderCLI did not open the streams within {timeout_s:g} s"
            )

    def stop(self, timeout_s: float = 30.0) -> None:
        """Press Enter, the way the CLI closes its file; end the process only if that fails."""
        if self.process.poll() is not None:
            return
        try:
            if self.process.stdin is not None:
                self.process.stdin.write(b"\n")
                self.process.stdin.close()
            self.process.wait(timeout=timeout_s)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait(timeout=10)


@contextmanager
def record_session(
    record_dir: Path, stream_specs: list[dict[str, Any]]
) -> Iterator[RecordedSession]:
    """Record the given LSL streams to one XDF for the duration of the block.

    ``LabRecorderCLI <file.xdf> <query> [<query> ...]`` (1.18.1, the version of BRINGUP_SOP.md) looks
    for the streams once, when it starts, and exits with code 2 if a query matches none: the outlets
    must exist before this is called.

    Raises:
        LabRecorderNotFoundError: If the CLI is not installed or not on the
            configured path. Starting a session that writes nothing is worse
            than failing loudly here.
    """
    cli = find_labrecorder_cli()
    if cli is None:
        raise LabRecorderNotFoundError(
            "LabRecorderCLI was not found; cannot start the continuous XDF recording."
        )
    if not stream_specs:
        raise LabRecorderError("no stream to record")

    record_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    xdf_path = record_dir / f"synapse_{stamp}.xdf"
    with xdf_path.with_suffix(".log").open("wb") as log:
        process = subprocess.Popen(  # noqa: S603 - path comes from an explicit lookup
            [str(cli), str(xdf_path), *(stream_query(spec) for spec in stream_specs)],
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    session = RecordedSession(process=process, xdf_path=xdf_path)
    completed_cleanly = False
    try:
        yield session
        completed_cleanly = True
    finally:
        session.stop()
        produced = xdf_path.is_file()
        write_session_metadata(
            record_dir / "session_meta.json",
            {
                "xdf_path": str(xdf_path),
                "recorder": str(cli),
                "returncode": process.returncode,
                "streams": [str(spec["name"]) for spec in stream_specs],
                "produced": produced,
            },
        )
        # One writer is one truth: a session that ran to completion WITHOUT
        # producing an XDF file must not quietly hand the gate over to the
        # recovery spool. (Raising only when the body itself completed keeps
        # a genuine in-session exception intact for the caller.)
        if completed_cleanly and not produced:
            raise LabRecorderError(
                f"LabRecorderCLI produced no XDF file under {record_dir} "
                f"(recorder exit code {process.returncode}); "
                "the continuous recording does not exist"
            )
