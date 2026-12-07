"""MVP-2.19: the first power-on must make every fault visible and recoverable.

The drivers, the scheduler and ``app_main`` only build under ESP-IDF, so these are guards on the
source (the fix is in the code, in the right order); only the shared I2C bus has a behavioural test
(``test_firmware_w2_sensor_hardening.py``). What can prove the band behaves is the ESP-IDF build
(``firmware-band`` in the pipeline) and a board: ``docs/increments/MVP2_19_FIRST_POWER_ON.md`` says so.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAND = ROOT / "firmware" / "esp32_band"
COMMON = ROOT / "firmware" / "common"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _body(code: str, signature: str) -> str:
    """The function that starts at ``signature``, up to its closing brace at column 0."""
    start = code.index(signature)
    return code[start : code.index("\n}\n", start)]


# --- a read that fails leaves a hole in the sequence, never a silent shift of the timeline ----------


def test_an_ecg_adc_error_is_counted_as_a_lost_sample() -> None:
    body = _body(_text(COMMON / "sensors" / "ecg_ad8232.cpp"), "esp_err_t ecg_ad8232_read(")
    read = body.index("adc_oneshot_read(")
    lost = body.index("s_ctx.lost_unreported++", read)
    assert lost < body.index("return err;", read), "counted before the error is returned"
    assert lost < body.index("ecg_stuck_update("), "and before anything that needs a good sample"


def test_an_imu_bus_error_is_counted_and_the_scheduler_is_told() -> None:
    code = _text(COMMON / "sensors" / "imu_icm20948.cpp")
    read = _body(code, "esp_err_t imu_icm20948_read(")
    fail = read.index("if (rd != ESP_OK)")
    assert fail < read.index("s_ctx.lost_unreported++") < read.index("return rd;")
    assert "uint32_t imu_icm20948_take_lost(" in code
    take = _body(code, "uint32_t imu_icm20948_take_lost(")
    assert "s_ctx.lost_unreported = 0;" in take
    assert "uint32_t imu_icm20948_take_lost(" in _text(COMMON / "sensors" / "imu_icm20948.h")
    assert ".take_lost = imu_icm20948_take_lost" in _text(BAND / "sensors" / "synapse_sensors.c")


def test_the_scheduler_does_not_also_count_what_the_drivers_count() -> None:
    """The loss accounting lives in the drivers (take_lost): a second count in the task would double it."""
    task = _text(COMMON / "scheduler" / "sensor_scheduler.cpp").split("void sensor_task_fn", 1)[1]
    assert task.count("sample_counts[config->type]++") == 1, (
        "only the delivered sample takes a number"
    )


def test_a_sensor_that_stops_answering_is_reported_once_and_when_it_comes_back() -> None:
    sched = _text(COMMON / "scheduler" / "sensor_scheduler.cpp")
    task = sched.split("void sensor_task_fn", 1)[1]
    assert "++scheduler->consecutive_errors[config->type] == SENSOR_SCHEDULER_STALL_READS" in task
    assert "scheduler->consecutive_errors[config->type] = 0;" in task
    assert "answers again" in task
    # NOT_FOUND ("nothing new yet") is not a failure: it must not count towards a stall
    counted = task.index("consecutive_errors[config->type]")
    assert task.rindex("rd != ESP_ERR_NOT_FOUND", 0, counted) < counted
    assert "consecutive_errors" in _text(COMMON / "scheduler" / "sensor_scheduler.h")
    # the wire contract keeps its meaning: sensor_health is still "initialised", set by note_init only
    sensors = _text(BAND / "sensors" / "synapse_sensors.c")
    assert len(re.findall(r"s_sensor_health\s*(\|=|&=)", sensors)) == 2


# --- the IMU comes back after a warm reset --------------------------------------------------------------


def test_the_imu_selects_bank_0_before_who_am_i_and_resets_only_a_confirmed_chip() -> None:
    cfg = _body(_text(COMMON / "sensors" / "imu_icm20948.cpp"), "static esp_err_t imu_configure(")
    bank0 = cfg.index("icm20948_select_bank(ICM20948_BANK_0)")
    who = cfg.index("ICM20948_REG_WHO_AM_I")
    verdict = cfg.index("whoami != 0xEA")
    reset = cfg.index("ICM20948_REG_PWR_MGMT_1, 0x80")
    assert bank0 < who < verdict < reset, (
        "bank 0, WHO_AM_I, and only then the reset (0x68 is shared)"
    )
    assert "vTaskDelay" in cfg[reset : cfg.index("ICM20948_REG_PWR_MGMT_1, 0x01")], (
        "the reset needs time"
    )


# --- the battery -----------------------------------------------------------------------------------------


def test_the_battery_is_not_read_without_a_divider_and_the_mean_counts_only_good_reads() -> None:
    code = _text(BAND / "power" / "synapse_power.c")
    body = _body(code, "static uint16_t battery_mv_unchecked(void) {")
    gate = body.index("#ifndef CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED")
    assert (
        body.index("return 0;", gate) < body.index("#else", gate) < body.index("adc_oneshot_read(")
    )
    assert "const int samples = 8;" in body
    assert "acc += adc_raw;\n            ok++;" in body
    assert "if (ok == 0) return 0;" in body
    assert "acc /= ok;" in body
    assert "acc /= samples" not in body
    assert body.rstrip().endswith("#endif")


def test_the_divider_option_is_off_on_the_bench_and_on_in_the_product() -> None:
    kconfig = _text(BAND / "config" / "Kconfig")
    block = re.search(
        r"^config SYNAPSE_BATTERY_DIVIDER_FITTED\b(.*?)(?=^config )", kconfig, re.S | re.M
    )
    assert block, "the option is declared"
    assert re.search(r"^\s*default n\s*$", block.group(1), re.M)
    for name in ("sdkconfig.defaults", "sdkconfig.defaults.core", "sdkconfig.defaults.bench"):
        assert "SYNAPSE_BATTERY_DIVIDER_FITTED" not in _text(BAND / name), name
    assert "CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED=y" in _text(BAND / "sdkconfig.defaults.product")


# --- boot order and reboot loops -----------------------------------------------------------------------


def test_signal_quality_is_initialised_before_any_sensor_task_exists() -> None:
    main = _text(BAND / "main" / "app_main.c")
    boot = main[main.index("void app_main") :]
    sq = boot.index("synapse_signal_quality_init()")
    assert sq < boot.index("synapse_sensors_init()") < boot.index("synapse_sensors_start()")
    assert boot.count("synapse_signal_quality_init()") == 1
    assert "if (ret != ESP_OK)" in boot[sq : boot.index("synapse_sensors_init()")], (
        "a failure is reported"
    )


def test_no_module_init_aborts_the_band() -> None:
    """ESP_ERROR_CHECK reboots: a missing GPS module or a bad processor must not reboot-loop the band."""
    for path in (
        BAND / "signal_quality" / "synapse_signal_quality.c",
        BAND / "acquisition" / "synapse_acquisition.c",
        BAND / "sensors" / "gps_max_m10s.c",
    ):
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", _text(path), flags=re.S)
        assert "ESP_ERROR_CHECK" not in code, path.name


def test_a_failed_signal_quality_init_releases_what_it_took() -> None:
    body = _body(
        _text(BAND / "signal_quality" / "synapse_signal_quality.c"),
        "esp_err_t synapse_signal_quality_init(",
    )
    fail = body.index("if (err != ESP_OK)")
    assert "vSemaphoreDelete(g_quality_mutex)" in body[fail:]
    assert "g_initialized = true;" in body[fail:], (
        "and the success path still comes after the failure"
    )


# --- the task watchdog -------------------------------------------------------------------------------------


def test_the_main_loop_and_the_sensor_tasks_are_on_the_task_watchdog() -> None:
    main = _text(BAND / "main" / "app_main.c")
    loop = main[main.index('"Entering main loop"') :]
    assert (
        loop.index("esp_task_wdt_add(NULL)")
        < loop.index("while (1)")
        < loop.index("esp_task_wdt_reset()")
    )

    task = _text(COMMON / "scheduler" / "sensor_scheduler.cpp").split("void sensor_task_fn", 1)[1]
    assert task.index("esp_task_wdt_add(NULL)") < task.index("vTaskDelayUntil(")
    delay = task.index("vTaskDelayUntil(&last_wake")
    assert delay < task.index("esp_task_wdt_reset()") < task.index("scheduler->running", delay), (
        "reset before the 'running' check: a stopped scheduler is not a hang"
    )
    # a task deleted from outside leaves the watchdog first
    sensors = _text(BAND / "sensors" / "synapse_sensors.c")
    assert sensors.index("esp_task_wdt_delete(s_sensor_task[i])") < sensors.index(
        "vTaskDelete(s_sensor_task[i])"
    )


def test_a_hung_task_reboots_the_product_and_only_reports_on_the_bench() -> None:
    assert "CONFIG_ESP_TASK_WDT_PANIC=y" in _text(BAND / "sdkconfig.defaults.product")
    for name in ("sdkconfig.defaults", "sdkconfig.defaults.core", "sdkconfig.defaults.bench"):
        assert "ESP_TASK_WDT_PANIC" not in _text(BAND / name), name
    ci = _text(ROOT / ".woodpecker" / "ci.yml")
    assert '"^CONFIG_ESP_TASK_WDT_PANIC=y" sdkconfig' in ci
    assert '"^CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED=y" sdkconfig' in ci
    assert '"^# CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED is not set" sdkconfig' in ci
