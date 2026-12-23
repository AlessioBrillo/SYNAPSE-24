/**
 * @file imu_icm42688.c
 * @brief ICM-42688-P driver (see imu_icm42688.h).
 *
 * Polled like the ICM-20948: the part samples at 100 or 200 Hz, at least twice the poll, so every
 * poll finds a fresh sample.
 * ponytail: the 2 kB FIFO is not used; read it in bursts if the 50 Hz polls cost too much power.
 */
#include "imu_icm42688.h"

#include <math.h>
#include <stdio.h>
#include <string.h>
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "synapse_selftest.h"

static const char *TAG = "imu_icm42688";

#define REG_DEVICE_CONFIG      0x11
#define REG_ACCEL_DATA_X1      0x1F /* accel XYZ then gyro XYZ, big-endian, contiguous */
#define REG_PWR_MGMT0          0x4E
#define REG_GYRO_CONFIG0       0x4F
#define REG_ACCEL_CONFIG0      0x50
#define REG_GYRO_ACCEL_CONFIG0 0x52
#define REG_WHO_AM_I           0x75
#define REG_BANK_SEL           0x76

#define WHO_AM_I_VALUE 0x47
#define ODR_200HZ      0x07
#define ODR_100HZ      0x08
/* Both filters at max(400 Hz, ODR) / 20 = 20 Hz: below half of the 50 Hz poll. */
#define FILTER_20HZ    0x66

#define DEG_TO_RAD 0.017453292519943295f

typedef struct {
    imu_icm42688_config_t config;
    bool initialized;
    bool bus_held;
    float accel_scale; /* g per count */
    float gyro_scale;  /* rad/s per count */
    uint32_t lost_unreported;
} ctx_t;

static ctx_t s_ctx;

#define CHK(x) do { esp_err_t e_ = (x); if (e_ != ESP_OK) { \
    ESP_LOGE(TAG, "%s failed: %s", #x, esp_err_to_name(e_)); return e_; } } while (0)

static esp_err_t reg_write(uint8_t reg, uint8_t value)
{
    const uint8_t buf[2] = {reg, value};
    return synapse_i2c_write(s_ctx.config.i2c_port, (uint8_t)s_ctx.config.i2c_addr, buf, sizeof(buf));
}

static esp_err_t reg_read(uint8_t reg, uint8_t *data, size_t len)
{
    return synapse_i2c_write_read(s_ctx.config.i2c_port, (uint8_t)s_ctx.config.i2c_addr, &reg, 1, data, len);
}

/* Full-scale codes halve the range at every step, from 16 g and 2000 dps. -1: not a range of the part. */
static int fs_code(int widest, int wanted)
{
    for (int code = 0; code < 4; code++) {
        if ((widest >> code) == wanted) {
            return code;
        }
    }
    return -1;
}

static esp_err_t configure(const imu_icm42688_config_t *c)
{
    const int accel_fs = fs_code(16, c->accel_fsr_g);
    const int gyro_fs = fs_code(2000, c->gyro_fsr_dps);
    /* One register read serves both sensors, so they share one rate. */
    if (accel_fs < 0 || gyro_fs < 0 || c->accel_odr_hz < 1 || c->accel_odr_hz > 100 ||
        c->gyro_odr_hz != c->accel_odr_hz) {
        ESP_LOGE(TAG, "invalid IMU config: accel %d g @ %d Hz, gyro %d dps @ %d Hz", c->accel_fsr_g,
                 c->accel_odr_hz, c->gyro_fsr_dps, c->gyro_odr_hz);
        return ESP_ERR_INVALID_ARG;
    }

    CHK(reg_write(REG_BANK_SEL, 0)); /* a reset of the ESP alone leaves the chip in its last bank */
    uint8_t who = 0;
    CHK(reg_read(REG_WHO_AM_I, &who, 1));
    if (who != WHO_AM_I_VALUE) {
        ESP_LOGE(TAG, "WHO_AM_I 0x%02X, expected 0x47: not an ICM-42688-P (or a clone)", who);
        return ESP_ERR_NOT_FOUND;
    }
    CHK(reg_write(REG_DEVICE_CONFIG, 0x01)); /* soft reset: back to the documented defaults */
    vTaskDelay(pdMS_TO_TICKS(10));

    const uint8_t odr = c->accel_odr_hz > 50 ? ODR_200HZ : ODR_100HZ;
    CHK(reg_write(REG_GYRO_CONFIG0, (uint8_t)((gyro_fs << 5) | odr)));
    CHK(reg_write(REG_ACCEL_CONFIG0, (uint8_t)((accel_fs << 5) | odr)));
    CHK(reg_write(REG_GYRO_ACCEL_CONFIG0, FILTER_20HZ));
    CHK(reg_write(REG_PWR_MGMT0, 0x0F)); /* both in low-noise mode; no write for 200 us after this */
    vTaskDelay(pdMS_TO_TICKS(100));      /* and the gyro needs 45 ms to settle */

    s_ctx.accel_scale = (float)c->accel_fsr_g / 32768.0f;
    s_ctx.gyro_scale = (float)c->gyro_fsr_dps / 32768.0f * DEG_TO_RAD;
    return ESP_OK;
}

esp_err_t imu_icm42688_init(const imu_icm42688_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    (void)imu_icm42688_deinit(NULL); /* re-init without a deinit: do not leak the bus reference */
    memset(&s_ctx, 0, sizeof(s_ctx));
    s_ctx.config = *config;

    CHK(synapse_i2c_acquire(config->i2c_port, config->sda_gpio_num, config->scl_gpio_num, config->i2c_freq_hz));
    s_ctx.bus_held = true;
    const esp_err_t err = configure(config);
    if (err != ESP_OK) {
        (void)imu_icm42688_deinit(NULL);
        return err;
    }
    s_ctx.initialized = true;
    ESP_LOGI(TAG, "ICM-42688-P initialized (addr 0x%02X, %d g, %d dps, poll %d Hz)", config->i2c_addr,
             config->accel_fsr_g, config->gyro_fsr_dps, config->accel_odr_hz);
    return ESP_OK;
}

/* a[3] in g, w[3] in rad/s, without the per-unit bias. */
static esp_err_t read_axes(float a[3], float w[3])
{
    uint8_t d[12];
    const esp_err_t err = reg_read(REG_ACCEL_DATA_X1, d, sizeof(d));
    if (err != ESP_OK) {
        return err;
    }
    for (int i = 0; i < 3; i++) {
        a[i] = (float)(int16_t)(((uint16_t)d[2 * i] << 8) | d[2 * i + 1]) * s_ctx.accel_scale;
        w[i] = (float)(int16_t)(((uint16_t)d[6 + 2 * i] << 8) | d[7 + 2 * i]) * s_ctx.gyro_scale;
    }
    return ESP_OK;
}

esp_err_t imu_icm42688_read(sensor_sample_t *sample, void *user_ctx)
{
    (void)user_ctx;
    if (!s_ctx.initialized) {
        return ESP_ERR_INVALID_STATE;
    }
    float a[3], w[3];
    const esp_err_t err = read_axes(a, w);
    if (err != ESP_OK) {
        s_ctx.lost_unreported++; /* the slot passed without a sample: a hole, not a shifted timeline */
        return err;
    }
    for (int i = 0; i < 3; i++) {
        a[i] -= (float)s_ctx.config.accel_bias_mg[i] * 0.001f;
        w[i] -= (float)s_ctx.config.gyro_bias_mdps[i] * 0.001f * DEG_TO_RAD;
    }
    sample->data.imu.ax = a[0];
    sample->data.imu.ay = a[1];
    sample->data.imu.az = a[2];
    sample->data.imu.gx = w[0];
    sample->data.imu.gy = w[1];
    sample->data.imu.gz = w[2];
    sample->data.imu.mx = 0.0f;
    sample->data.imu.my = 0.0f;
    sample->data.imu.mz = 0.0f;
    return ESP_OK;
}

uint32_t imu_icm42688_take_lost(void *user_ctx)
{
    (void)user_ctx;
    const uint32_t lost = s_ctx.lost_unreported;
    s_ctx.lost_unreported = 0;
    return lost;
}

esp_err_t imu_icm42688_deinit(void *user_ctx)
{
    (void)user_ctx;
    if (s_ctx.bus_held) {
        synapse_i2c_release(s_ctx.config.i2c_port);
        s_ctx.bus_held = false;
    }
    s_ctx.initialized = false;
    return ESP_OK;
}

esp_err_t imu_icm42688_self_test(char *detail, size_t len)
{
    if (!s_ctx.initialized) {
        snprintf(detail, len, "not initialised");
        return ESP_ERR_INVALID_STATE;
    }
    uint8_t who = 0;
    float a[3] = {0}, w[3] = {0};
    esp_err_t err = reg_read(REG_WHO_AM_I, &who, 1);
    if (err == ESP_OK) {
        err = read_axes(a, w);
    }
    if (err != ESP_OK) {
        snprintf(detail, len, "I2C: %s", esp_err_to_name(err));
        return err;
    }
    if (who != WHO_AM_I_VALUE) {
        snprintf(detail, len, "WHO_AM_I 0x%02X, expected 0x47", who);
        return ESP_FAIL;
    }
    if (!st_imu_rest_ok(a[0], a[1], a[2], w[0], w[1], w[2])) {
        snprintf(detail, len, "not at rest or scaled wrong: a=(%.2f %.2f %.2f) g, w=(%.2f %.2f %.2f) rad/s",
                 (double)a[0], (double)a[1], (double)a[2], (double)w[0], (double)w[1], (double)w[2]);
        return ESP_FAIL;
    }
    snprintf(detail, len, "id 0x47, |a|=%.2f g at rest",
             (double)sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]));
    return ESP_OK;
}
