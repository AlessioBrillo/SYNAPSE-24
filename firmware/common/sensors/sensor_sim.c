/**
 * @file sensor_sim.c
 * @brief Simulated ECG, PPG and IMU (see sensor_sim.h).
 */
#include "sensor_sim.h"

#include <math.h>
#include <stdio.h>
#include "esp_log.h"

static const char *TAG = "sensor_sim";

#define BEAT_US       (60000000 / SENSOR_SIM_BPM)
#define ECG_PERIOD_US 2000
#define PPG_PERIOD_US 20000
#define TWO_PI        6.283185307f

/* A chip with a clock of its own: sample n is due at first_us + n * period, whenever it is polled.
 * No FIFO to overflow, so a late poll finds every sample waiting. */
typedef struct {
    int64_t period_us;
    int64_t next_us; /* 0: not started; the first poll is sample 0 */
    int64_t polled_us;
    int64_t beat_us; /* phase of the next sample within its beat */
} source_t;

static source_t s_ecg = {.period_us = ECG_PERIOD_US};
static source_t s_ppg = {.period_us = PPG_PERIOD_US};

static void restart(source_t *s)
{
    s->next_us = 0;
    s->polled_us = 0;
    s->beat_us = 0;
}

static bool more(const source_t *s)
{
    return s->next_us != 0 && s->next_us <= s->polled_us;
}

/* Stamps the sample and gives its phase; ESP_ERR_NOT_FOUND = nothing new, as the real drivers say. */
static esp_err_t next(source_t *s, sensor_sample_t *sample, float *phase)
{
    s->polled_us = sample->timestamp_us;
    if (s->next_us == 0) {
        s->next_us = s->polled_us;
    }
    if (!more(s)) {
        return ESP_ERR_NOT_FOUND;
    }
    sample->timestamp_us = s->next_us;
    sample->lsl_timestamp_us = s->next_us;
    *phase = (float)s->beat_us / (float)BEAT_US;
    s->next_us += s->period_us;
    s->beat_us = (s->beat_us + s->period_us) % BEAT_US;
    return ESP_OK;
}

static esp_err_t simulated(char *detail, size_t len)
{
    snprintf(detail, len, "SIMULATED, no chip was asked");
    return ESP_OK;
}

/* --- ECG: a 1 mV R wave (sigma 12 ms) in the middle of each beat ---------------------------------- */

esp_err_t sim_ecg_init(const sim_ecg_config_t *config)
{
    (void)config;
    restart(&s_ecg);
    ESP_LOGW(TAG, "SIMULATED sensors: %d bpm, this band measures nothing", SENSOR_SIM_BPM);
    return ESP_OK;
}

esp_err_t sim_ecg_read(sensor_sample_t *sample, void *user_ctx)
{
    (void)user_ctx;
    float phase = 0.0f;
    const esp_err_t err = next(&s_ecg, sample, &phase);
    if (err != ESP_OK) {
        return err;
    }
    const float z = (phase - 0.5f) * (float)BEAT_US / 12000.0f;
    sample->data.ecg.voltage_mv = expf(-0.5f * z * z);
    return ESP_OK;
}

bool sim_ecg_has_more(void *user_ctx) { (void)user_ctx; return more(&s_ecg); }
uint32_t sim_ecg_take_lost(void *user_ctx) { (void)user_ctx; return 0; }
esp_err_t sim_ecg_deinit(void *user_ctx) { (void)user_ctx; return ESP_OK; }
bool sim_ecg_is_lead_off(void *user_ctx) { (void)user_ctx; return false; }
bool sim_ecg_is_signal_stuck(void *user_ctx) { (void)user_ctx; return false; }
esp_err_t sim_ecg_self_test(char *detail, size_t len) { return simulated(detail, len); }

/* --- PPG: a pulse of 2 % on a constant light, the same in the three colours ------------------------ */

esp_err_t sim_ppg_init(const ppg_max30102_config_t *config)
{
    (void)config;
    restart(&s_ppg);
    return ESP_OK;
}

esp_err_t sim_ppg_read(sensor_sample_t *sample, void *user_ctx)
{
    (void)user_ctx;
    float phase = 0.0f;
    const esp_err_t err = next(&s_ppg, sample, &phase);
    if (err != ESP_OK) {
        return err;
    }
    const float light = 1.0f - 0.01f * cosf(TWO_PI * phase);
    sample->data.ppg.red = 80000.0f * light;
    sample->data.ppg.ir = 100000.0f * light;
    sample->data.ppg.green = 40000.0f * light;
    /* The real driver feeds the quality index too: the heart rate of the band depends on it. */
    ppg_sqi_result_t sqi;
    (void)ppg_sqi_process_sample(sample->data.ppg.red, sample->data.ppg.ir, sample->timestamp_us, &sqi);
    return ESP_OK;
}

bool sim_ppg_has_more(void *user_ctx) { (void)user_ctx; return more(&s_ppg); }
uint32_t sim_ppg_take_lost(void *user_ctx) { (void)user_ctx; return 0; }
uint32_t sim_ppg_skipped_samples(void) { return 0; }
esp_err_t sim_ppg_deinit(void *user_ctx) { (void)user_ctx; return ESP_OK; }
esp_err_t sim_ppg_get_sqi(ppg_sqi_result_t *result) { return ppg_sqi_get_latest(result); }
esp_err_t sim_ppg_self_test(char *detail, size_t len) { return simulated(detail, len); }

/* --- IMU: one sample per poll, like the real driver ------------------------------------------------ */

esp_err_t sim_imu_init(const sim_imu_config_t *config) { (void)config; return ESP_OK; }

esp_err_t sim_imu_read(sensor_sample_t *sample, void *user_ctx)
{
    (void)user_ctx;
    sample->data.imu.ax = sample->data.imu.ay = 0.0f;
    sample->data.imu.az = 1.0f;
    sample->data.imu.gx = sample->data.imu.gy = sample->data.imu.gz = 0.0f;
    sample->data.imu.mx = sample->data.imu.my = sample->data.imu.mz = 0.0f;
    return ESP_OK;
}

uint32_t sim_imu_take_lost(void *user_ctx) { (void)user_ctx; return 0; }
esp_err_t sim_imu_deinit(void *user_ctx) { (void)user_ctx; return ESP_OK; }
esp_err_t sim_imu_self_test(char *detail, size_t len) { return simulated(detail, len); }
