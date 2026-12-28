/**
 * @file app_main.c
 * @brief Synapse Band v1 - Main Application Entry Point
 * 
 * Firmware per Synapse Band v1 (wrist wearable: ECG+PPG+IMU+GPS+Temp)
 * Architettura: FreeRTOS + ESP-IDF 5.5.5, BLE GATT Server + FIT + Provisioning + OTA
 */

#include <string.h>
#include <sys/time.h>
#include <time.h>
#include "sdkconfig.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/event_groups.h"
#include "esp_system.h"
#include "esp_heap_caps.h"
#include "esp_task_wdt.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_err.h"
#include "esp_efuse.h"
// The MAC helper lives in esp_mac.h (the esp_hw_support component) since
// IDF 5.x: including only esp_efuse.h leaves the call undeclared.
#include "esp_mac.h"
#include "nvs_flash.h"
#include "driver/gpio.h"
#include "synapse_link_security.h"
#include "esp_ota_ops.h"
#include "esp_app_desc.h"
#include "esp_partition.h"

#include "ble_gatt_server.h"
#include "ble_research_service.h"
#include "wired_sync_handler.h"
#if defined(CONFIG_SYNAPSE_FEATURE_FIT_STORAGE)
#include "fit_writer.h"
#endif
#if defined(CONFIG_SYNAPSE_FEATURE_PROVISIONING)
#include "synapse_provisioning.h"
#endif
#if defined(CONFIG_SYNAPSE_FEATURE_OTA)
#include "synapse_ota.h"
#endif
#include "synapse_acquisition.h"
#include "synapse_sensors.h"
#include "synapse_factory.h"
#include "synapse_edge_ai.h"
#include "synapse_signal_quality.h"
#include "synapse_config.h"
#include "synapse_identity.h"
#include "synapse_calibration.h"
#include "synapse_factory_cli.h"
#include "synapse_power.h"
#include "synapse_feature_map.h"
#include "synapse_rr.h"

static const char *TAG = "SYNAPSE_BAND";

#if defined(CONFIG_SYNAPSE_FEATURE_WIRED_SYNC)
static synapse_wired_sync_t s_wired_sync = {0};
#endif

// Event bits for system state
#define PROVISIONING_DONE_BIT   BIT1
#define OTA_IN_PROGRESS_BIT     BIT2
#define ACQUISITION_RUNNING_BIT BIT3

static EventGroupHandle_t s_system_events;

#if defined(CONFIG_SYNAPSE_RR_ENABLE)
static synapse_rr_t s_rr;  // beat detector fed from the infrared PPG samples
#endif

// Consumer contract v2 glue. The BLE layer owns the wire format; what the band knows
// (sensor health, counters, whether the raw streams run) is provided from here.
static bool s_transmitting = true;

// The phone sends the time on every connection (control point set_time): the band has no
// RTC and no network. Everything that needs a date (the night window, FIT timestamps)
// waits for it.
static void on_set_time(uint64_t epoch_ms)
{
    struct timeval tv = {
        .tv_sec = (time_t)(epoch_ms / 1000ULL),
        .tv_usec = (suseconds_t)((epoch_ms % 1000ULL) * 1000ULL),
    };
    if (settimeofday(&tv, NULL) == 0) {
        ESP_LOGI(TAG, "wall clock set from the phone: %llu ms", (unsigned long long)epoch_ms);
    } else {
        ESP_LOGW(TAG, "settimeofday failed");
    }
}

static void on_transmit_request(bool on)
{
    s_transmitting = on;
    (void)synapse_research_service_set_transmitting(on);
}

// What is present on the pod: the sensors that initialised, plus the power monitor (INA219).
static uint8_t device_health_mask(void)
{
    uint8_t mask = synapse_sensors_health_mask();
    if (synapse_sensors_temperature_ok()) {
        mask |= SYNAPSE_V2_HEALTH_TEMP;
    }
    if (synapse_power_has_measured_current()) {
        mask |= SYNAPSE_V2_HEALTH_POWER;
    }
    return mask;
}

// PDR-01: an OTA image is only confirmed after the new firmware has proved
// itself. Uptime alone is not health: all active sensors must be up and no
// sample may have been lost to an overflow. A band that boots the candidate
// image with a dead sensor rolls back after three attempts instead of keeping
// a broken update.
#if defined(CONFIG_SYNAPSE_FEATURE_OTA)
static bool s_ota_baseline_set;
static int64_t s_ota_baseline_s;
static uint32_t s_ota_ring_baseline;
static uint32_t s_ota_dropped_baseline;

static bool ota_health_ok(void)
{
    const uint8_t required =
        SYNAPSE_V2_HEALTH_ECG | SYNAPSE_V2_HEALTH_PPG | SYNAPSE_V2_HEALTH_IMU;
    if ((device_health_mask() & required) != required) {
        return false;
    }
    // Baseline at 20 s, verdict 10 s later: only loss NEW in that window disqualifies the image (a
    // transient overflow at boot must not make an update unconfirmable). The baseline used to be
    // taken at the first call after 30 s, which then confirmed at once: the check decided nothing.
    // New loss restarts the window, so the image is confirmed only after 10 clean seconds.
    const int64_t up_s = esp_timer_get_time() / 1000000;
    if (up_s < 20) {
        return false;
    }
    const uint32_t ring = synapse_research_service_ring_overflow();
    const uint32_t dropped = synapse_sensors_dropped_samples();
    if (!s_ota_baseline_set) {
        s_ota_ring_baseline = ring;
        s_ota_dropped_baseline = dropped;
        s_ota_baseline_s = up_s;
        s_ota_baseline_set = true;
        return false;
    }
    if (ring != s_ota_ring_baseline || dropped != s_ota_dropped_baseline) {
        s_ota_baseline_set = false;  // new loss: restart the window
        return false;
    }
    return up_s - s_ota_baseline_s >= 10;
}
#endif

// Bits shared by the feature frame and the status record (config/hardware.yaml ble.consumer_v2.flags).
// t_dev_ms is the low 32 bits of the uptime in ms: it wraps after 49.7 days, and a consumer that
// unwraps it needs to know that it did.
static uint8_t common_flags(void)
{
    uint8_t flags = s_transmitting ? SYNAPSE_V2_FLAG_TRANSMITTING : 0;
    if (synapse_sensors_ecg_lead_off()) {
        flags |= SYNAPSE_V2_FLAG_LEAD_OFF;
    }
    if (synapse_sensors_ecg_signal_absent()) {
        flags |= SYNAPSE_V2_FLAG_ECG_SIGNAL_ABSENT;
    }
    if (((uint64_t)esp_timer_get_time() / 1000u) >> 32) {
        flags |= SYNAPSE_V2_FLAG_CLOCK_WRAPPED;
    }
    return flags;
}

static void fill_status(synapse_status_v2_t *st)
{
    st->tier = (uint8_t)synapse_acquisition_get_tier();
    st->sensor_health = device_health_mask();
    st->flags = common_flags();
    st->uptime_s = (uint32_t)(esp_timer_get_time() / 1000000);
    st->epoch_wraps = (uint16_t)synapse_research_service_epoch_wraps();
    // Both rings: the research service's and the scheduler's (a sample the scheduler could not
    // store never reached the research service, and used to vanish without a trace).
    st->ring_overflow = synapse_research_service_ring_overflow() + synapse_sensors_dropped_samples();
    st->stale_samples = synapse_research_service_stale_samples();
    st->dropped_frames = synapse_research_service_dropped_frames();
    st->read_errors = synapse_sensors_read_errors();
    // First 4 bytes of the ELF SHA256, big-endian: the same hex the IDF boot log prints as
    // "ELF file SHA256", so a status frame can be matched to a build by eye.
    const uint8_t *sha = esp_app_get_description()->app_elf_sha256;
    st->fw_build = ((uint32_t)sha[0] << 24) | ((uint32_t)sha[1] << 16) |
                   ((uint32_t)sha[2] << 8) | (uint32_t)sha[3];
    st->ppg_skipped = synapse_sensors_ppg_skipped();
    st->power_dropped = synapse_research_service_power_dropped();
}

// Consumer feature stream (Averyn integration).
// synapse_ble_gatt_push_heart_rate() and push_feature_v2() are rate-limited internally; we call
// them every main-loop tick and let them drop when the gate is closed, so the
// radio never dominates the power budget.

void app_main(void)
{
    ESP_LOGI(TAG, "=== Synapse Band v1 Starting ===");
    ESP_LOGI(TAG, "Firmware version: %s", CONFIG_SYNAPSE_FIRMWARE_VERSION);
    ESP_LOGI(TAG, "Hardware version: %s", CONFIG_SYNAPSE_HARDWARE_VERSION);

    // 1. Initialize NVS
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    // 2. Create system event group
    s_system_events = xEventGroupCreate();
    if (s_system_events == NULL) {
        ESP_LOGE(TAG, "Failed to create event group");
        return;
    }

    // 3. Load hardware configuration
    ret = synapse_config_load();
    if (ret != ESP_OK) {
        // No advertising, no sensors, no factory writes: a band whose saved or
        // compiled configuration is invalid must not look healthy on a bench.
        ESP_LOGE(TAG, "Config load failed, refusing to boot: %s", esp_err_to_name(ret));
        return;
    }

    // 3a. Device identity must exist before the factory shell or the sensor
    //     layer load the per-unit calibration: the record is bound to this
    //     serial and a record for another band is refused.
    {
        uint8_t mac[6] = {0};
        // A failed eFuse read leaves mac[] zeroed: SYN-000000000000 used to be
        // treated as a valid serial by every layer but the FIT exporter. Fail
        // before identity init so no placeholder identity is ever advertised.
        esp_err_t id_err = esp_efuse_mac_get_default(mac);
        if (id_err != ESP_OK) {
            ESP_LOGE(TAG, "eFuse MAC read failed, refusing to boot: %s",
                     esp_err_to_name(id_err));
            return;
        }
        if (!synapse_identity_mac_is_valid(mac)) {
            ESP_LOGE(TAG, "eFuse MAC is all-zero, refusing to boot without identity");
            return;
        }
        char serial[SYNAPSE_IDENTITY_SERIAL_MAX];
        snprintf(serial, sizeof(serial), "SYN-%02X%02X%02X%02X%02X%02X",
                 mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
        id_err = synapse_identity_init(serial);
        if (id_err != ESP_OK) {
            // Never advertise the placeholder serial and never let the factory
            // shell seal a calibration record with it.
            ESP_LOGE(TAG, "identity init failed, refusing to boot: %s", esp_err_to_name(id_err));
            return;
        }
        synapse_ble_gatt_set_device_info("Synapse", "Band v1", synapse_identity_serial(),
                                         CONFIG_SYNAPSE_FIRMWARE_VERSION,
                                         CONFIG_SYNAPSE_HARDWARE_VERSION);
    }

    // 3b. Factory calibration shell on the USB serial console. Compiled only
    //     with CONFIG_SYNAPSE_FACTORY_MODE: a production image has no command
    //     that can overwrite the per-unit gain.
#if defined(CONFIG_SYNAPSE_FACTORY_MODE)
    synapse_factory_cli_start();
#endif

    // 4a. Signal quality BEFORE the sensors: its processors also initialise themselves lazily from the
    //     sensor path, and an init that ran after the tasks had started would memset their state from
    //     this core while a sensor task is using it. A failure here costs the quality metrics only.
    ret = synapse_signal_quality_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Signal quality init failed (quality metrics off): %s", esp_err_to_name(ret));
    }

    // 4. Initialize sensors (ECG, PPG, IMU, GPS, Temp)
    //    band-core build: ECG + PPG + IMU only.
    ret = synapse_sensors_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Sensor init failed: %s", esp_err_to_name(ret));
        return;
    }

    // 4b. (the sensor tasks start at 12a, just before their only consumers exist)

    // 5. (signal quality: initialised at 4a, before the sensor tasks exist)

    // 6. Initialize Edge AI models (stress triage, motion classifier).
    //    ponytail: off until the interpreter/arena bug is fixed (see Kconfig help).
#if defined(CONFIG_SYNAPSE_FEATURE_EDGE_AI)
    ret = synapse_edge_ai_init();
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "Edge AI init failed: %s", esp_err_to_name(ret));
    }
#endif

    // 7. Initialize FIT writer (SPIFFS). Gated by the Kconfig flag: the
    //    band-core build (sdkconfig.defaults.core) ships without FIT storage,
    //    and a mount failure must not abort the boot of a device whose
    //    dataset path is the BLE research service, not the flash file.
#if defined(CONFIG_SYNAPSE_FEATURE_FIT_STORAGE)
    ret = synapse_fit_init();
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "FIT init failed (%s): FIT recording disabled",
                 esp_err_to_name(ret));
    }
#endif

    // 8. Initialize BLE GATT Server
    ret = synapse_ble_gatt_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "BLE GATT init failed: %s", esp_err_to_name(ret));
        return;
    }

    synapse_ble_gatt_set_status_provider(fill_status);
    synapse_ble_gatt_set_transmit_handler(on_transmit_request);
    synapse_ble_gatt_set_time_handler(on_set_time);

    // 8b. The Synapse Research Service (raw samples + on-device timestamps)
    //     is registered by synapse_ble_gatt_init(), BEFORE the NimBLE host
    //     task starts: after the host starts, ble_gatts_add_svcs() fails
    //     with BLE_HS_EBUSY. It is the dataset path
    //     (config/hardware.yaml -> raw_frame) and is independent of the
    //     consumer feature stream registered above.

    // 9. Initialize provisioning module
#if defined(CONFIG_SYNAPSE_FEATURE_PROVISIONING)
    ret = synapse_provisioning_init(s_system_events);
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "Provisioning init failed: %s", esp_err_to_name(ret));
    }
#endif

    // 10. Initialize OTA module
#if defined(CONFIG_SYNAPSE_FEATURE_OTA)
    ret = synapse_ota_init();
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "OTA init failed: %s", esp_err_to_name(ret));
    }
#endif

    // 11. Initialize acquisition FSM (T0/T1/T2)
    ret = synapse_acquisition_init(s_system_events);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Acquisition init failed: %s", esp_err_to_name(ret));
        return;
    }

    // 11b. Start acquisition FSM task (1Hz tier transitions T0/T1/T2).
    // Without this the FSM stays inert and no tier change can ever occur.
    ret = synapse_acquisition_start();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Acquisition start failed: %s", esp_err_to_name(ret));
        return;
    }

    // 12. Initialize power management
    synapse_power_init();

    // 12b. Route measured power telemetry onto the research service's POWER
    //      stream. The power module stays BLE-agnostic: the wiring happens
    //      here (Architecture.md §23-31 decoupled pod/hub).
    synapse_power_set_telemetry_sink(synapse_research_service_submit_power);
    synapse_power_set_battery_sink(synapse_ble_gatt_battery_changed);

    // 12a. Start the sensor tasks only now. Started at 4b, they filled the 256-deep sample queue in
    //      ~0.4 s while NimBLE, the FIT mount (a first boot formats 1.4 MB of SPIFFS) and the power
    //      init ran, and every boot reported a ring overflow nobody had caused. From here the factory
    //      test (12b') or the main loop (14) drains the queue within milliseconds.
    ret = synapse_sensors_start();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Sensor start failed: %s", esp_err_to_name(ret));
        return;
    }

    // 12b'. Factory test (CONFIG_SYNAPSE_FACTORY_MODE, off in every shipped profile): bus scan,
    //       self-tests and 10 s of acquisition, one PASS/FAIL on the console. Runs before the
    //       main loop, so it is the only consumer of the sample queue while it lasts.
#if defined(CONFIG_SYNAPSE_FACTORY_MODE)
    (void)synapse_factory_run();
#endif

    // 12c. Wired sync (GPIO 10; 27 is a flash pin on the N8R8) as HUB output: the forearm hub is the tier
    //      reference for a second pod. The driver ships now so the two-pod
    //      bench in the SOP can measure the pod↔pod residual; emitting the
    //      pulse is a G2 feature (real head pod on a second body site), so
    //      nothing drives the line during single-pod bringup.
#if defined(CONFIG_SYNAPSE_FEATURE_WIRED_SYNC)
    esp_err_t wired_rc = synapse_wired_sync_init(&s_wired_sync, SYNAPSE_SYNC_ROLE_HUB);
    if (wired_rc != ESP_OK) {
        ESP_LOGW(TAG, "wired sync init failed: %s", esp_err_to_name(wired_rc));
    }
#endif

    // 13. Check if provisioning is needed
#if defined(CONFIG_SYNAPSE_FEATURE_PROVISIONING)
    bool provisioned = synapse_provisioning_is_complete();
    if (!provisioned) {
        ESP_LOGI(TAG, "Device not provisioned, starting provisioning mode");
        synapse_ble_gatt_start_advertising_provisioning();
    } else {
        ESP_LOGI(TAG, "Device provisioned, starting normal operation");
        synapse_ble_gatt_start_advertising_normal();
    }
#else
    // Provisioning is compiled out (band-core): the device is always
    // provisioned, so it advertises in normal mode.
    ESP_LOGI(TAG, "Provisioning disabled, starting normal operation");
    synapse_ble_gatt_start_advertising_normal();
#endif

    // 14. Main loop - runs acquisition FSM and handles events
#if defined(CONFIG_SYNAPSE_RR_ENABLE)
    synapse_rr_init(&s_rr);
#endif
    // BOOT, held with the band running, forgets the paired phones. Not at power-on: there it
    // starts the ROM downloader.
    const gpio_config_t boot_btn = {
        .pin_bit_mask = 1ULL << GPIO_NUM_0, .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    ESP_ERROR_CHECK(gpio_config(&boot_btn));
    int64_t boot_down_us = 0;
    ESP_LOGI(TAG, "Entering main loop");
    // Subscribe this task to the task watchdog only now: the boot above can legitimately take longer
    // than its timeout (CONFIG_ESP_TASK_WDT_TIMEOUT_S). A stuck loop then shows up as a TWDT report
    // naming this task on the bench, and as a panic + reboot in the product image
    // (CONFIG_ESP_TASK_WDT_PANIC=y in sdkconfig.defaults.product).
    (void)esp_task_wdt_add(NULL);
    while (1) {
        (void)esp_task_wdt_reset();
        // Drain the sensor queue into the on-device processors AND the raw
        // research stream. The research service never derives features; it
        // forwards samples so the host can rebuild the full dataset.
        synapse_sensor_sample_t sample;
        for (int n = 0; n < 64 && synapse_sensors_get_sample(&sample) == ESP_OK; n++) {
            synapse_signal_quality_process(&sample.base);
#if defined(CONFIG_SYNAPSE_RR_ENABLE)
            if (sample.base.type == SENSOR_TYPE_PPG) {
                (void)synapse_rr_push(&s_rr, sample.base.data.ppg.ir, sample.base.timestamp_us);
            }
#endif
            synapse_research_service_submit(&sample.base);
        }

        // --- Consumer feature stream (Averyn integration) --------------------
        // Push a real feature frame every main-loop tick; push_feature_v2() rate-
        // limits internally and drops silently when nothing is
        // subscribed. Values come from the signal-quality and edge-AI modules
        // (no placeholders). When stress triage is not yet valid we emit
        // stress_level=3 (unknown) so Averyn never shows a fabricated class.
        {
            ppg_quality_t ppg = {0};
            stress_triage_t stress = {0};
            (void)synapse_signal_quality_get_ppg(&ppg);
#if defined(CONFIG_SYNAPSE_FEATURE_EDGE_AI)
            (void)synapse_edge_ai_get_latest_stress(&stress);
#endif

            uint8_t stress_level = SYNAPSE_STRESS_UNKNOWN;
            if (stress.valid) {
                if (stress.predicted_class == 0) stress_level = 0;   // baseline
                else if (stress.predicted_class == 1) stress_level = 1; // stress
                else if (stress.predicted_class == 2) stress_level = 2; // artifact
            }

            // 0xFF means "not available" and 0xFFFF means "invalid": a
            // fabricated 0 would be read as a perfect measurement (or, for
            // the heart rate, as a dead patient), which is worse than saying
            // "no value".
            uint16_t hr_bpm = 0xFFFF;   // invalid heart rate
            uint8_t ppg_sqi = 0xFF;     // not available
            uint8_t ppg_map = 0xFF;     // not available
            uint8_t ecg_quality = 0xFF; // the signal-quality module exposes no
                                       // validated ECG quality yet
            // `valid` is never cleared by the quality module: without an age check the heart
            // rate and the quality freeze at the last value once the finger leaves the sensor.
            if (ppg.valid && synapse_is_fresh(esp_timer_get_time(), ppg.timestamp_us,
                                              SYNAPSE_PPG_MAX_AGE_US)) {
                // synapse_hr_to_u16: rounded, and 0 / NaN / implausible bpm is "invalid"
                // (0 bpm is not a legal Heart Rate Measurement Value either).
                hr_bpm = synapse_hr_to_u16(ppg.hr_bpm);
                ppg_sqi = synapse_unit_to_u8(ppg.sqi);
                ppg_map = synapse_unit_to_u8(ppg.motion_artifact_prob);
            }

            (void)synapse_ble_gatt_push_heart_rate(hr_bpm);  // 0xFFFF if invalid

            // Consumer contract v2: the same measurements, with everything not measured
            // left at its NA sentinel (a consumer reads null, never 0).
            synapse_feature_v2_t v2;
            synapse_feature_v2_init_na(&v2);
            v2.t_dev_ms = (uint32_t)(esp_timer_get_time() / 1000);
            v2.heart_rate_bpm = hr_bpm;
            v2.ppg_sqi = ppg_sqi;
            v2.ecg_quality = ecg_quality;
            v2.motion_artifact = ppg_map;  // v1's ppg_map: the PPG window is motion-corrupted
            if (stress.valid) v2.stress_level = stress_level;  // otherwise it stays NA (null)
            v2.sensor_health = device_health_mask();
            v2.flags |= common_flags();
#if defined(CONFIG_SYNAPSE_RR_ENABLE)
            // RR and HRV leave only with a frame that really goes out and only from a fresh,
            // clean reading: otherwise they stay NA. The intervals are looked at (peek) here and
            // consumed (commit) only once the frame was queued: a tick whose frame is held back
            // or refused must not eat them.
            if (!synapse_ble_gatt_feature_v2_ready()) {
                // Nobody can be told (not subscribed, or an MTU too small for a frame): do not pile
                // up the uptime's history for the first frame to carry as one rr_count.
                synapse_rr_commit(&s_rr);
            }
            synapse_rr_expire(&s_rr, esp_timer_get_time());
            // An unpublishable window (low SQI, motion) still sends its frame, with RR as NA: the
            // intervals found in it are consumed with that frame on purpose, never reported late.
            bool rr_in_frame = false;
            if (synapse_ble_gatt_feature_v2_due()) {
                rr_in_frame = true;
                uint16_t rr_units[4];
                const uint32_t n_rr = synapse_rr_peek(&s_rr, rr_units, 4);
                const int publishable = synapse_rr_publishable(
                    ppg_sqi != SYNAPSE_NA_U8, ppg.sqi, ppg.motion_artifact_prob);
                if (publishable && n_rr > 0) {
                    const uint32_t held = n_rr < 4 ? n_rr : 4;
                    v2.rr_last = rr_units[held - 1];
                    // How many intervals happened since the last frame: more than one means the
                    // others were not carried, and a consumer must not pretend they were.
                    v2.rr_count = (uint8_t)(n_rr < 254 ? n_rr : 254);
                }
                float rmssd = 0.0f, sdnn = 0.0f;
                if (publishable && synapse_rr_hrv(&s_rr, &rmssd, &sdnn)) {
                    v2.rmssd_ms = (uint16_t)(rmssd < 65534.0f ? rmssd + 0.5f : 65534.0f);
                    v2.sdnn_ms = (uint16_t)(sdnn < 65534.0f ? sdnn + 0.5f : 65534.0f);
                }
            }
#endif
            const esp_err_t feature_rc = synapse_ble_gatt_push_feature_v2(&v2);
#if defined(CONFIG_SYNAPSE_RR_ENABLE)
            if (rr_in_frame && feature_rc == ESP_OK) {
                synapse_rr_commit(&s_rr);
            }
#else
            (void)feature_rc;
#endif
            (void)synapse_ble_gatt_push_status();
        }
        // --------------------------------------------------------------------

        // Handle acquisition FSM tick (T0/T1/T2 state machine)
        synapse_acquisition_tick();

        // Handle provisioning if in progress
#if defined(CONFIG_SYNAPSE_FEATURE_PROVISIONING)
        synapse_provisioning_process();
#endif

        // Handle OTA if in progress. Confirmation is a one-way, explicit act:
        // never on boot, only after the new image has been healthy for 30 s.
#if defined(CONFIG_SYNAPSE_FEATURE_OTA)
        if (ota_health_ok()) {
            (void)synapse_ota_confirm();
        }
        synapse_ota_process();
#endif

        // Once, 30 s in: how much of the main stack was never touched (bytes on ESP-IDF). The
        // bench reads it to size CONFIG_ESP_MAIN_TASK_STACK_SIZE from a measurement.
        static bool s_stack_logged;
        if (!s_stack_logged && esp_timer_get_time() > 30 * 1000000LL) {
            s_stack_logged = true;
            ESP_LOGI(TAG, "main stack: %u bytes never used of %u",
                     (unsigned)uxTaskGetStackHighWaterMark(NULL),
                     (unsigned)CONFIG_ESP_MAIN_TASK_STACK_SIZE);
            ESP_LOGI(TAG, "internal heap: %u bytes free at the lowest point",
                     (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
        }

        // Process BLE events
        synapse_ble_gatt_process_events();
        if (synapse_forget_held(&boot_down_us, gpio_get_level(GPIO_NUM_0) == 0, esp_timer_get_time())) {
            synapse_ble_gatt_forget_phones();
        }

        // Power management tick (self-limited to 1 Hz)
        synapse_power_tick();


        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

// Public API for other modules to get/set system events
EventGroupHandle_t synapse_get_system_events(void)
{
    return s_system_events;
}

void synapse_set_provisioning_done(bool done)
{
    if (done) {
        xEventGroupSetBits(s_system_events, PROVISIONING_DONE_BIT);
    } else {
        xEventGroupClearBits(s_system_events, PROVISIONING_DONE_BIT);
    }
}

bool synapse_is_provisioning_done(void)
{
    return (xEventGroupGetBits(s_system_events) & PROVISIONING_DONE_BIT) != 0;
}

void synapse_set_ota_in_progress(bool in_progress)
{
    if (in_progress) {
        xEventGroupSetBits(s_system_events, OTA_IN_PROGRESS_BIT);
    } else {
        xEventGroupClearBits(s_system_events, OTA_IN_PROGRESS_BIT);
    }
}

bool synapse_is_ota_in_progress(void)
{
    return (xEventGroupGetBits(s_system_events) & OTA_IN_PROGRESS_BIT) != 0;
}