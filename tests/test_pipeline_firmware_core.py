"""The Woodpecker `firmware-band` step must build three core-derived firmwares.

The audit found the second build was a copy of the first: the variable was spelled
``SDKCONFIG_DEFAULT`` (ESP-IDF reads ``SDKCONFIG_DEFAULTS``), and ``idf.py fullclean`` leaves
``sdkconfig`` in place, which makes ESP-IDF ignore the defaults files altogether. The gate called a
"band-core" green that had never been configured.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".woodpecker" / "ci.yml"


def _commands() -> list[str]:
    doc = yaml.safe_load(CI.read_text(encoding="utf-8"))
    step = next(s for s in doc["steps"] if s["name"] == "firmware-band")
    return [str(c) for c in step["commands"]]


def test_the_bench_builds_use_the_variable_esp_idf_reads() -> None:
    commands = _commands()
    bench = [c for c in commands if "sdkconfig.defaults.kit2" in c and "idf.py build" in c]
    assert len(bench) == 2, "band-kit2 and band-sim"
    assert (
        bench[0]
        .strip()
        .startswith('SDKCONFIG_DEFAULTS="sdkconfig.defaults.kit2;sdkconfig.defaults"')
    )
    assert "sdkconfig.defaults.sim" in bench[1]
    assert not any("SDKCONFIG_DEFAULT=" in c for c in commands), "the misspelt variable is back"


def test_sdkconfig_is_removed_before_the_bench_build() -> None:
    commands = _commands()
    bench_at = next(i for i, c in enumerate(commands) if "sdkconfig.defaults.kit2" in c)
    full_at = next(
        i for i, c in enumerate(commands) if c.strip() == "idf.py build" or "band-full" in c
    )
    removal = [i for i, c in enumerate(commands) if c.strip() == "rm -f sdkconfig"]
    assert removal, (
        "without it the defaults files are ignored and the bench build is band-full again"
    )
    assert full_at < removal[0] < bench_at


def test_the_bench_build_proves_its_profile() -> None:
    commands = _commands()
    bench_at = next(i for i, c in enumerate(commands) if "sdkconfig.defaults.kit2" in c)
    after = commands[bench_at + 1 :]
    assert any("CONFIG_SYNAPSE_FEATURE_GPS is not set" in c for c in after)
    assert any("CONFIG_SYNAPSE_FEATURE_FIT_STORAGE is not set" in c for c in after)


def test_the_bench_profile_really_turns_those_features_off() -> None:
    core = (ROOT / "firmware" / "esp32_band" / "sdkconfig.defaults.kit2").read_text(
        encoding="utf-8"
    )
    assert "CONFIG_SYNAPSE_FEATURE_GPS=n" in core
    assert "CONFIG_SYNAPSE_FEATURE_FIT_STORAGE=n" in core


def test_the_product_build_disables_the_raw_path() -> None:
    commands = _commands()
    product = [c for c in commands if "sdkconfig.defaults.product" in c and "idf.py build" in c]
    assert len(product) == 1
    assert any("CONFIG_SYNAPSE_PRODUCT_MODE=y" in c for c in commands)
    assert any("CONFIG_SYNAPSE_FACTORY_MODE is not set" in c for c in commands)
    profile = (ROOT / "firmware" / "esp32_band" / "sdkconfig.defaults.product").read_text(
        encoding="utf-8"
    )
    assert "CONFIG_SYNAPSE_PRODUCT_MODE=y" in profile
    assert "CONFIG_SYNAPSE_FACTORY_MODE=n" in profile


def test_the_flagged_rr_code_is_built_too() -> None:
    """CONFIG_SYNAPSE_RR_ENABLE is off in the product: without a build with it on, it could rot."""
    commands = _commands()
    rr = [c for c in commands if "sdkconfig.rr" in c and "idf.py build" in c]
    assert len(rr) == 1
    assert "SDKCONFIG_DEFAULTS=" in rr[0]
    assert any("CONFIG_SYNAPSE_RR_ENABLE=y" in c for c in commands)
    flags = (ROOT / "firmware" / "esp32_band" / "sdkconfig.rr").read_text(encoding="utf-8")
    assert "CONFIG_SYNAPSE_RR_ENABLE=y" in flags
