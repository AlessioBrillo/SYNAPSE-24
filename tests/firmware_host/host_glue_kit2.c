/* Simulated chips for the Kit 2.0 drivers: a MAX30001 behind synapse_spi, and an ICM-42688-P and a
 * MAX30101 behind synapse_i2c. The drivers are the real files; only the wires are fake.
 */
#include <string.h>

#include "ecg_fifo_clock.h"
#include "ecg_max3000x.h"
#include "imu_icm42688.h"
#include "ppg_max30102.h"
#include "synapse_i2c.h"
#include "synapse_spi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

const char *esp_err_to_name(esp_err_t e) { (void)e; return "err"; }
void vTaskDelay(TickType_t t) { (void)t; }

/* --- MAX30001 ---------------------------------------------------------------------------------- */
static uint32_t s_reg[128];
static int32_t s_fifo[64];
static int s_fifo_n, s_fifo_rd, s_overflow, s_line, s_reads_past_end, s_fifo_resets, s_info_reads, s_spi_open;

void ecg_sim_reset(void)
{
    memset(s_reg, 0, sizeof(s_reg));
    s_reg[0x0F] = 0x510000u;
    s_fifo_n = s_fifo_rd = s_overflow = s_line = s_reads_past_end = s_fifo_resets = s_info_reads = 0;
}
void ecg_sim_push(int32_t code) { if (s_fifo_n < 64) s_fifo[s_fifo_n++] = code; }
void ecg_sim_overflow(void) { s_overflow = 1; }
void ecg_sim_line(int stuck) { s_line = stuck; } /* 0 ok, 1 data line high, 2 data line low */
void ecg_sim_set(int reg, uint32_t v) { s_reg[reg & 127] = v; }
uint32_t ecg_sim_get(int reg) { return s_reg[reg & 127]; }
int ecg_sim_reads_past_end(void) { return s_reads_past_end; }
int ecg_sim_fifo_resets(void) { return s_fifo_resets; }
int ecg_sim_is_open(void) { return s_spi_open; }

esp_err_t synapse_spi_open(const synapse_spi_config_t *c) { (void)c; s_spi_open = 1; return ESP_OK; }
void synapse_spi_close(void) { s_spi_open = 0; }
esp_err_t synapse_spi_transfer(const uint8_t *tx, uint8_t *rx, size_t len)
{
    (void)len;
    const uint8_t reg = tx[0] >> 1;
    uint32_t v = 0;
    if (!s_spi_open) return ESP_ERR_INVALID_STATE;
    if (!(tx[0] & 1u)) {
        const uint32_t w = ((uint32_t)tx[1] << 16) | ((uint32_t)tx[2] << 8) | tx[3];
        if (reg == 0x0A || reg == 0x09) { s_fifo_n = s_fifo_rd = 0; s_overflow = 0; s_fifo_resets += reg == 0x0A; }
        else if (reg != 0x08) s_reg[reg] = w;
        return ESP_OK;
    }
    if (reg == 0x21) {
        if (s_overflow) v = 7u << 3;
        else if (s_fifo_rd >= s_fifo_n) { v = 6u << 3; s_reads_past_end++; }
        else {
            const int last = s_fifo_rd + 1 == s_fifo_n;
            v = (((uint32_t)s_fifo[s_fifo_rd++] & 0x3FFFFu) << 6) | ((last ? 2u : 0u) << 3) | 7u;
            if (last) s_fifo_n = s_fifo_rd = 0;
        }
    } else if (reg == 0x0F) {
        v = s_info_reads++ == 0 ? 0u : s_reg[0x0F]; /* the first read after a reset is not valid */
    } else {
        v = s_reg[reg];
    }
    if (s_line == 1) v = 0xFFFFFFu;
    if (s_line == 2) v = 0u;
    rx[1] = (uint8_t)(v >> 16); rx[2] = (uint8_t)(v >> 8); rx[3] = (uint8_t)v;
    return ESP_OK;
}

int ecg_init(void)
{
    const ecg_max3000x_config_t c = {.sclk_gpio = 12, .mosi_gpio = 11, .miso_gpio = 13, .cs_gpio = 14};
    return ecg_max3000x_init(&c);
}
/* What the scheduler does with one poll: read, take_lost, again while there is more. Returns the count. */
int ecg_poll(int64_t now_us, int64_t *ts, float *mv, uint32_t *lost, int *err)
{
    int n = 0;
    *lost = 0;
    do {
        sensor_sample_t s;
        memset(&s, 0, sizeof(s));
        s.timestamp_us = now_us;
        *err = ecg_max3000x_read(&s, NULL);
        if (*err != ESP_OK) break;
        *lost += ecg_max3000x_take_lost(NULL);
        ts[n] = s.timestamp_us;
        mv[n++] = s.data.ecg.voltage_mv;
    } while (ecg_max3000x_has_more(NULL));
    return n;
}
int ecg_lead_off(void) { return ecg_max3000x_is_lead_off(NULL); }
int ecg_stuck(void) { return ecg_max3000x_is_signal_stuck(NULL); }
int ecg_self_test(char *d, size_t n) { return ecg_max3000x_self_test(d, n); }

/* --- I2C: one register file per address; the MAX30101 FIFO register does not auto-increment ------- */
static uint8_t s_i2c[128][256];
static uint8_t s_ppg_fifo[32 * 9];
static int s_ppg_len, s_ppg_rd, s_i2c_fail, s_refs;
static int s_ppg_fail_at = -1; /* byte of the FIFO data at which the bus dies; -1 = never */

void i2c_sim_reset(void)
{
    memset(s_i2c, 0, sizeof(s_i2c));
    s_i2c[0x68][0x75] = 0x47;
    s_i2c[0x57][0xFF] = 0x15;
    s_ppg_len = s_ppg_rd = s_i2c_fail = 0;
    s_ppg_fail_at = -1;
}
void i2c_sim_set(int addr, int reg, int v) { s_i2c[addr][reg] = (uint8_t)v; }
int i2c_sim_get(int addr, int reg) { return s_i2c[addr][reg]; }
void i2c_sim_fail(int on) { s_i2c_fail = on; }
int i2c_sim_refs(void) { return s_refs; }
void ppg_sim_fail_at(int byte) { s_ppg_fail_at = byte; }
void ppg_sim_fifo(const uint8_t *d, int n) { memcpy(s_ppg_fifo, d, (size_t)n); s_ppg_len = n; s_ppg_rd = 0; }

esp_err_t synapse_i2c_acquire(int p, int sda, int scl, uint32_t f) { (void)p; (void)sda; (void)scl; (void)f; s_refs++; return ESP_OK; }
void synapse_i2c_release(int p) { (void)p; s_refs--; }
esp_err_t synapse_i2c_write(int p, uint8_t a, const uint8_t *d, size_t n)
{
    (void)p; (void)n;
    if (s_i2c_fail) return ESP_FAIL;
    if (!(a == 0x57 && d[0] == 0x09 && d[1] == 0x40)) s_i2c[a][d[0]] = d[1]; /* RESET clears itself */
    return ESP_OK;
}
esp_err_t synapse_i2c_write_read(int p, uint8_t a, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)p; (void)wn;
    if (s_i2c_fail) return ESP_FAIL;
    if (a == 0x57 && w[0] == 0x07 && s_ppg_fail_at >= 0 && s_ppg_rd >= s_ppg_fail_at) return ESP_FAIL;
    for (size_t i = 0; i < rn; i++) {
        if (a == 0x57 && w[0] == 0x07) r[i] = s_ppg_rd < s_ppg_len ? s_ppg_fifo[s_ppg_rd++] : 0;
        else r[i] = s_i2c[a][(uint8_t)(w[0] + i)];
    }
    return ESP_OK;
}

int imu_init(int accel_g, int gyro_dps, int hz)
{
    imu_icm42688_config_t c;
    memset(&c, 0, sizeof(c));
    c.i2c_addr = 0x68; c.gpio_int = -1; c.accel_fsr_g = accel_g; c.gyro_fsr_dps = gyro_dps;
    c.accel_odr_hz = hz; c.gyro_odr_hz = hz; c.accel_bias_mg[2] = 100;
    return imu_icm42688_init(&c);
}
int imu_read(float *v)
{
    sensor_sample_t s;
    memset(&s, 0x55, sizeof(s));
    const int e = imu_icm42688_read(&s, NULL);
    if (e == ESP_OK) memcpy(v, &s.data.imu, 9 * sizeof(float));
    return e;
}
uint32_t imu_lost(void) { return imu_icm42688_take_lost(NULL); }
int imu_deinit(void) { return imu_icm42688_deinit(NULL); }
int imu_self_test(char *d, size_t n) { return imu_icm42688_self_test(d, n); }

/* The PPG driver also feeds the signal-quality module, which is not under test here. */
esp_err_t ppg_sqi_process_sample(float r, float i, int64_t t, ppg_sqi_result_t *o) { (void)r; (void)i; (void)t; (void)o; return ESP_OK; }
esp_err_t ppg_sqi_get_latest(ppg_sqi_result_t *o) { (void)o; return ESP_OK; }

int ppg_init(int green)
{
    ppg_max30102_config_t c;
    memset(&c, 0, sizeof(c));
    c.i2c_addr = 0x57; c.gpio_int = -1; c.led_current_red = 0x1F; c.led_current_ir = 0x1F;
    c.led_current_green = (uint8_t)green; c.pulse_width = 3; c.adc_range = 3;
    return ppg_max30102_init(&c);
}
int ppg_read(int64_t now_us, float *v)
{
    sensor_sample_t s;
    memset(&s, 0, sizeof(s));
    s.timestamp_us = now_us;
    const int e = ppg_max30102_read(&s, NULL);
    v[0] = s.data.ppg.red; v[1] = s.data.ppg.ir; v[2] = s.data.ppg.green;
    return e;
}
/* One poll as the scheduler does it: every sample of the burst, its stamps in ts[32]. < 0: the error. */
int ppg_poll(int64_t now_us, int64_t *ts)
{
    int n = 0;
    do {
        sensor_sample_t s;
        memset(&s, 0, sizeof(s));
        s.timestamp_us = now_us;
        const int e = ppg_max30102_read(&s, NULL);
        if (e != ESP_OK) return -1;
        ts[n++] = s.timestamp_us;
    } while (n < 32 && ppg_max30102_has_more(NULL));
    return n;
}
uint32_t ppg_lost(void) { return ppg_max30102_take_lost(NULL); }
