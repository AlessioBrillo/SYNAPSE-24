#!/usr/bin/env python3
"""Write and verify the per-unit calibration record over the USB serial CLI.

The band must be flashed with CONFIG_SYNAPSE_FACTORY_MODE=y. This script is the
host half of the firmware shell in firmware/esp32_band/main/synapse_factory_cli.c:

    uv run python scripts/factory_calibrate.py --port COM3 --dump
    uv run python scripts/factory_calibrate.py --port COM3 \
        --gain-json data/live_validation/gain.json --led 1F,1F --operator "A. Brillo"

A calibration is manufacturing data: the JSON record is written under
data/calibration/<serial>.json (gitignored), never into config/hardware.yaml.
Kconfig remains the default for an uncalibrated band.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.calibration_record import (  # noqa: E402
    canonical_record,
    serial_is_valid,
    transport_bundle,
)

CAL_DIR = ROOT / "data" / "calibration"

# The firmware treats these four `cal` subcommands as text; every other value
# is numeric and must stay an unquoted token.
TEXT_FIELDS = {
    "operator": "operator",
    "instrument": "instrument",
    "fw": "fw_version",
    "date": "date",
}
# Must match synapse_calibration.h (SYNAPSE_CAL_*_MAX). A value longer than
# these is truncated by the firmware's fixed-size buffers, so validate here
# rather than let the host record claim more provenance than the band stored.
TEXT_LIMITS = {"operator": 16, "instrument": 24, "fw": 16, "date": 16}

# Mirrors cal_has_provenance() in firmware/esp32_band/ble/ble_gatt_server.c:
# a BLE client may edit only a USB-calibrated record that already carries its
# measurement provenance. The host must refuse to *create* one without it,
# otherwise the band would reject every later per-unit configuration.
PROVENANCE_DUMP_KEYS = (
    "serial",
    "date",
    "operator",
    "instrument",
    "fw_version",
    "gain_uncertainty_pct_x100",
)


def missing_provenance(record: dict[str, object]) -> list[str]:
    """Fields a record needs before the firmware lets a BLE client edit it."""
    missing: list[str] = []
    for key in PROVENANCE_DUMP_KEYS:
        value = record.get(key)
        if value is None:
            missing.append(key)
        elif isinstance(value, int) and value == 0:
            # gain_uncertainty_pct_x100 = 0 means "not measured".
            missing.append(key)
        elif isinstance(value, str) and value == "":
            # Mirror cal_has_provenance(): a non-empty first byte is enough;
            # "0" is a legitimate (if odd) operator id and must not be refused.
            missing.append(key)
    return missing


def require_writable_provenance(transport: Transport, commands: list[str]) -> None:
    """Refuse to create a record the BLE path would be forbidden to edit later.

    Replay the pending writes on a fake copy of the band's current record and
    check the result against the firmware's provenance rule. An already
    fully-provenanced band may still be edited with a single value (e.g. a new
    LED pair), so only a partial *result* is refused.
    """
    current = parse_dump(transport.send("cal dump"))
    if not missing_provenance(current):
        return
    simulated = FakeTransport(record=dict(current))
    for command in commands:
        reply = simulated.send(command)
        if reply.startswith("ERR"):
            raise ValueError(f"factory command refused: {command}: {reply}")
    missing = missing_provenance(parse_dump(simulated.send("cal dump")))
    if missing:
        raise ValueError(
            "a first calibration write needs complete provenance "
            f"(missing: {', '.join(missing)}); pass --instrument, --fw, "
            "--uncertainty and --operator"
        )


def check_text_field(key: str, value: str) -> str:
    """Reject a provenance value the firmware cannot store verbatim."""
    limit = TEXT_LIMITS[key]
    if len(value) > limit:
        raise ValueError(f"{key} must be at most {limit} characters, got {len(value)}")
    return value


def shell_quote(value: str) -> str:
    """Quote a provenance value so the USB shell stores it whole.

    A quoted token is copied verbatim by the firmware; an unquoted token is
    cut at the first whitespace (which used to turn "A. Brillo" into "A.").
    Literal quotes and newlines cannot be expressed in that grammar and are
    refused here rather than silently corrupting the record.
    """
    if '"' in value or "\n" in value or "\r" in value:
        raise ValueError(f"provenance value cannot contain quotes or newlines: {value!r}")
    return f'"{value}"'


def parse_text_value(tail: str) -> str | None:
    """Mirror the firmware's text parser: quoted -> whole, unquoted -> first token.

    Malformed quoting (unterminated quote, junk after the closing quote, a
    stray quote in an unquoted token) maps to None, which both the fake
    transport and the tests treat as an ERR reply.
    """
    tail = tail.lstrip(" \t\r\n")
    if not tail:
        return None
    if tail.startswith('"'):
        end = tail.find('"', 1)
        if end < 0 or tail[end + 1 :].strip(" \t\r\n"):
            return None
        return tail[1:end] or None
    value = tail.split()[0]
    return None if '"' in value else value


class Transport(Protocol):
    def send(self, line: str) -> str:
        """Send one line and return the device's reply."""


@dataclass
class FakeTransport:
    """In-memory transport for offline tests and the dry-run mode."""

    record: dict[str, object] | None = None
    replies: list[str] | None = None

    def send(self, line: str) -> str:  # noqa: PLR0911, PLR0912 - a command shell is a dispatch table
        if self.record is None:
            self.record = {
                # A dry-run must look like a real band: a zeroed eFuse read is
                # no longer a usable identity anywhere in the chain.
                "serial": "SYN-A1B2C3D4E5F6",
                "source": "defaults",
                "ecg_gain_x100": 110000,
                "ecg_midrail_mv": 0,
                "ppg_led_red": 31,
                "ppg_led_ir": 31,
                "accel_bias_mg": [0, 0, 0],
                "gyro_bias_mdps": [0, 0, 0],
                "date": "",
                "operator": "",
                "instrument": "",
                "fw_version": "",
                "gain_uncertainty_pct_x100": 0,
                "noise_std_uv_x10": 0,
                "battery_capacity_mah": 0,
            }
        # Keep the tail intact: a quoted provenance value spans several words.
        words = line.strip().split(None, 2)
        if not words:
            return "ERR empty"
        if words == ["help"]:
            return "SYNAPSE factory calibration"
        if words[0] != "cal":
            return f"ERR unknown command: {words[0]}"
        if len(words) < 2:
            return "ERR bad command or arguments: cal"
        key = words[1]
        tail = words[2] if len(words) > 2 else ""
        if key == "dump":
            return json.dumps(self.record)
        if key == "erase":
            return "OK erased"
        if key == "save":
            return "OK saved"
        if key == "reboot":
            return "OK reboot"
        if key in TEXT_FIELDS:
            value = parse_text_value(tail)
            if value is None:
                return f"ERR bad {key} value"
            self.record[TEXT_FIELDS[key]] = value
            return f"OK {key}"
        values = tail.split()
        try:
            if key == "gain":
                self.record["ecg_gain_x100"] = int(values[0])
            elif key == "midrail":
                self.record["ecg_midrail_mv"] = int(values[0])
            elif key == "led":
                self.record["ppg_led_red"] = int(values[0], 16)
                self.record["ppg_led_ir"] = int(values[1], 16)
            elif key == "accel_bias":
                self.record["accel_bias_mg"] = [int(v) for v in values]
            elif key == "gyro_bias":
                self.record["gyro_bias_mdps"] = [int(v) for v in values]
            elif key == "uncertainty":
                self.record["gain_uncertainty_pct_x100"] = int(values[0])
            elif key == "noise":
                self.record["noise_std_uv_x10"] = int(values[0])
            elif key == "battery":
                self.record["battery_capacity_mah"] = int(values[0])
            else:
                return f"ERR bad command: {key}"
        except (IndexError, ValueError):
            return f"ERR bad command or arguments: {key}"
        return f"OK {key}"


class SerialTransport:
    """Real USB serial transport; imported lazily so --dry-run needs no port."""

    def __init__(self, port: str, baud: int = 115200, timeout: float = 2.0) -> None:
        import serial  # noqa: PLC0415 - optional until a real port is used

        self._port = port
        self._baud = baud
        self._timeout = timeout
        self._conn = serial.Serial(port, baudrate=baud, timeout=timeout)

    def send(self, line: str) -> str:
        self._conn.write((line.strip() + "\r\n").encode("ascii"))
        chunks: list[str] = []
        while True:
            raw = self._conn.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").strip()
            if text.startswith(("OK", "ERR", "{")):
                chunks.append(text)
                break
            if chunks or len(chunks) > 50:
                break
        return "\n".join(chunks)

    def reboot(self, timeout: float = 20.0) -> None:
        """Restart the band and wait until its shell answers ``cal dump`` again.

        A fixed sleep raced the boot: the next command could land on the dead
        handle of the old connection. Poll with a bounded deadline instead and
        fail loudly if the band never comes back. The dry-run path never makes
        a SerialTransport, so it is unaffected.
        """
        import time  # noqa: PLC0415 - only when a real reboot is requested

        import serial  # noqa: PLC0415 - already imported by __init__, kept local for clarity

        reply = self.send("cal reboot")
        if not reply.startswith("OK"):
            raise RuntimeError(f"cal reboot refused: {reply!r}")
        self._conn.close()

        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                self._conn = serial.Serial(
                    self._port, baudrate=self._baud, timeout=min(self._timeout, remaining)
                )
                # A valid record is the proof that the booted shell is live.
                parse_dump(self.send("cal dump"))
                return
            except (OSError, ValueError) as exc:
                last_error = exc
                self._conn.close()
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(min(0.25, remaining))
        raise RuntimeError(
            f"band did not answer `cal dump` within {timeout:g}s after reboot: {last_error}"
        )

    def close(self) -> None:
        self._conn.close()


def build_commands(args: argparse.Namespace) -> list[str]:  # noqa: PLR0915 - flat CLI dispatch table
    """Translate CLI options into firmware shell lines (pure, testable)."""
    commands: list[str] = []
    if args.gain is not None:
        if not 1 <= int(args.gain) <= 1_000_000:
            raise ValueError(f"gain must be 1..1000000 (x100), got {args.gain}")
        commands.append(f"cal gain {args.gain}")
    elif args.gain_json:
        # utf-8-sig: PowerShell 5.1's Out-File -Encoding utf8 writes a BOM.
        payload = json.loads(Path(args.gain_json).read_text(encoding="utf-8-sig"))
        x100 = payload.get("sdkconfig_ecg_gain")
        if x100 is None:
            raise ValueError(f"{args.gain_json} has no sdkconfig_ecg_gain")
        commands.append(f"cal gain {int(x100)}")
    if args.midrail is not None:
        commands.append(f"cal midrail {args.midrail}")
    if args.led:
        red, ir = (part.strip() for part in args.led.split(","))
        if not (1 <= int(red, 16) <= 255 and 1 <= int(ir, 16) <= 255):
            raise ValueError("LED codes must be 01..FF each (0 keeps the compiled default)")
        commands.append(f"cal led {red} {ir}")
    for flag, values, limit in (
        ("--accel-bias", args.accel_bias, 2000),
        ("--gyro-bias", args.gyro_bias, 20_000),
    ):
        if not values:
            continue
        ints = [int(value) for value in values]
        if any(not -limit <= value <= limit for value in ints):
            raise ValueError(f"{flag} values must be within -{limit}..{limit}")
    if args.accel_bias:
        commands.append("cal accel_bias " + " ".join(args.accel_bias))
    if args.gyro_bias:
        commands.append("cal gyro_bias " + " ".join(args.gyro_bias))
    if args.imu_json:
        payload = json.loads(Path(args.imu_json).read_text(encoding="utf-8"))
        accel = payload.get("accel_bias_mg")
        gyro = payload.get("gyro_bias_mdps")
        if not accel or not gyro:
            raise ValueError(f"{args.imu_json} needs accel_bias_mg and gyro_bias_mdps")
        commands.append("cal accel_bias " + " ".join(str(int(v)) for v in accel))
        commands.append("cal gyro_bias " + " ".join(str(int(v)) for v in gyro))
    if args.instrument:
        commands.append(
            f"cal instrument {shell_quote(check_text_field('instrument', args.instrument))}"
        )
    if args.fw:
        commands.append(f"cal fw {shell_quote(check_text_field('fw', args.fw))}")
    if args.uncertainty is not None:
        x100 = int(round(float(args.uncertainty) * 100))
        if not 0 <= x100 <= 10_000:  # firmware stores it as uint16_t
            raise ValueError(f"uncertainty must be 0..100 %, got {args.uncertainty}")
        commands.append(f"cal uncertainty {x100}")
    if args.noise_uv is not None:
        x10 = int(round(float(args.noise_uv) * 10))
        if not -32768 <= x10 <= 32767:  # firmware stores it as int16_t
            raise ValueError(f"noise must be within -3276.8..3276.7 uV, got {args.noise_uv}")
        commands.append(f"cal noise {x10}")
    battery = getattr(args, "battery", None)
    if battery is not None:
        # Same bounds as the BLE whitelist and device_profile.py: the USB shell
        # must not be able to persist a value that the radio path would refuse.
        if int(battery) < 100 or int(battery) > 10_000:
            raise ValueError(f"battery must be 100..10000 mAh, got {battery}")
        commands.append(f"cal battery {int(battery)}")
    if args.date:
        commands.append(f"cal date {shell_quote(check_text_field('date', args.date))}")
    elif not args.dry_run:
        commands.append(f"cal date {shell_quote(datetime.now(UTC).date().isoformat())}")
    if args.operator:
        commands.append(f"cal operator {shell_quote(check_text_field('operator', args.operator))}")
    if commands:
        commands.append("cal save")
    commands.append("cal dump")
    return commands


def parse_dump(reply: str) -> dict[str, object]:
    for raw_line in reversed(reply.splitlines()):
        stripped = raw_line.strip()
        if stripped.startswith("{"):
            record = json.loads(stripped)
            if not serial_is_valid(record.get("serial")):
                raise ValueError(f"device returned an invalid serial: {record.get('serial')!r}")
            return record
    raise ValueError(f"no calibration JSON in device reply: {reply!r}")


def write_record(record: dict[str, object]) -> Path:
    CAL_DIR.mkdir(parents=True, exist_ok=True)
    path = CAL_DIR / f"{record['serial']}.json"
    serial_port = path.open("w", encoding="utf-8")
    with serial_port as handle:
        # The band dumps `battery_capacity_mah`/`instrument`/...; the host
        # record must use the canonical names device_profile.verify expects.
        json.dump(canonical_record(record), handle, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911, PLR0915 - CLI surface
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM3", help="USB serial port of the band")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--dry-run", action="store_true", help="offline fake transport")
    parser.add_argument("--gain", type=int, help="measured gain as x100 (e.g. 110000)")
    parser.add_argument("--gain-json", help="output of scripts/g1_measure.py gain")
    parser.add_argument("--midrail", type=int, help="measured mid-rail in mV (metadata only)")
    parser.add_argument("--led", help="red,IR LED codes in hex, e.g. 1F,1F")
    parser.add_argument("--accel-bias", nargs=3, metavar=("X", "Y", "Z"))
    parser.add_argument("--gyro-bias", nargs=3, metavar=("X", "Y", "Z"))
    parser.add_argument("--imu-json", help="output of scripts/calibrate_imu.py")
    parser.add_argument("--instrument", help="serial/ID of the generator or meter used")
    parser.add_argument("--fw", help="firmware version used for the measurement")
    parser.add_argument("--uncertainty", type=float, help="gain uncertainty in percent")
    parser.add_argument("--noise-uv", type=float, help="shorted-input ECG noise in uV")
    parser.add_argument("--battery", type=int, help="fitted cell capacity in mAh")
    parser.add_argument("--date", help="YYYY-MM-DD")
    parser.add_argument("--operator", help="who performed the calibration")
    parser.add_argument("--dump", action="store_true", help="only print the current record")
    parser.add_argument("--serial", help="serial of the host record to export with --export")
    parser.add_argument(
        "--export",
        type=Path,
        help="write a hash-bound transport bundle for handing this unit to another PC",
    )
    parser.add_argument("--erase", action="store_true", help="drop the NVS record")
    parser.add_argument(
        "--reboot", action="store_true", help="restart the band after saving so the profile applies"
    )
    args = parser.parse_args(argv)

    if args.export:
        serial = str(args.serial or "").strip()
        if not serial_is_valid(serial):
            print("--export requires a real --serial SYN-<12 hex>", file=sys.stderr)
            return 2
        source = CAL_DIR / f"{serial}.json"
        if not source.is_file():
            print(f"no host calibration record for {serial}: {source}", file=sys.stderr)
            return 2
        record = canonical_record(json.loads(source.read_text(encoding="utf-8")))
        if str(record.get("serial") or "") != serial:
            print(f"record in {source} belongs to another serial", file=sys.stderr)
            return 2
        bundle = transport_bundle(serial, record)
        args.export.parent.mkdir(parents=True, exist_ok=True)
        args.export.write_text(
            json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"calibration transport written to {args.export}")
        return 0

    transport: Transport
    if args.dry_run:
        transport = FakeTransport()
    else:
        serial_transport = SerialTransport(args.port, args.baud)
        transport = serial_transport

    try:
        commands = (
            ["cal dump"] if args.dump else ["cal erase"] if args.erase else build_commands(args)
        )
        if commands and not (args.dump or args.erase or args.dry_run):
            require_writable_provenance(transport, commands)
        reply = ""
        for command in commands:
            reply = transport.send(command)
            if reply.startswith("ERR"):
                print(f"factory command failed: {command}: {reply}", file=sys.stderr)
                return 1
        record = parse_dump(reply) if not args.erase else {"serial": "erased"}
        if args.reboot:
            if not isinstance(transport, SerialTransport):
                print("--reboot needs a real serial port (not --dry-run)", file=sys.stderr)
                return 1
            transport.reboot()
            # The drivers read the per-unit record only at boot. Read it again
            # from the booted band so the host record reflects what is applied.
            record = parse_dump(transport.send("cal dump"))
        if args.erase:
            print("calibration record erased: the band uses Kconfig defaults")
            return 0
        if args.dump:
            # A dump is read-only evidence: bench_suite.py parses the JSON line
            # from stdout. Never write a host file just to look at the record —
            # only a real write command creates data/calibration/<serial>.json.
            print(json.dumps(record, sort_keys=True))
        elif args.dry_run:
            print(json.dumps(record, indent=2, sort_keys=True))
        else:
            path = write_record(record)
            print(f"calibration written to {path.relative_to(ROOT)}")
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"factory calibration failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if isinstance(transport, SerialTransport):
            transport.close()


if __name__ == "__main__":
    raise SystemExit(main())
