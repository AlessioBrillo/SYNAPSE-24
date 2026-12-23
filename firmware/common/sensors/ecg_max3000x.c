/**
 * @file ecg_max3000x.c
 * @brief MAX30001 / MAX30003 ECG driver (see ecg_max3000x.h).
 */
#include "ecg_max3000x.h"

#include <stdio.h>
#include <string.h>
#include "ecg_fifo_clock.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "synapse_spi.h"

static const char *TAG = "ecg_max3000x";

#define REG_STATUS    0x01
#define REG_SW_RST    0x08
#define REG_SYNCH     0x09
#define REG_FIFO_RST  0x0A
#define REG_INFO      0x0F
#define REG_CNFG_GEN  0x10
#define REG_CNFG_EMUX 0x14
#define REG_CNFG_ECG  0x15
#define REG_ECG_FIFO  0x21 /* one word per transaction (0x20 is the burst address) */

#define STATUS_PLLINT (1u << 8)
#define STATUS_LDOFF  0x0Fu /* LDOFF_PH, PL, NH, NL: which input is off, and to which side */

/* FMSTR = 01 (32000 Hz: 500 sps), EN_ECG, EN_DCLOFF = 01, IMAG = 010 (10 nA), VTH = 00 (+-300 mV),
 * EN_RBIAS = 01 with 100 Mohm on both inputs: two electrodes, no right-leg drive. */
#define CNFG_GEN_VALUE  0x181217u
/* ECG_RATE = 00 (500 sps), ECG_GAIN = 00 (20 V/V, +-50 mV), DHPF 0.5 Hz, DLPF = 10 (100 Hz). */
#define CNFG_ECG_VALUE  0x006000u
#define CNFG_EMUX_VALUE 0x000000u /* both input switches closed (they are open after a reset) */

/* mV = code * VREF / (2^17 * gain), VREF = 1000 mV. */
#define MV_PER_CODE (1000.0f / (131072.0f * 20.0f))

#define ETAG_VALID_EOF 2u
#define ETAG_FAST_EOF  3u
#define ETAG_EMPTY     6u
#define ETAG_OVERFLOW  7u

#define FIFO_WORDS    32u
#define STUCK_SAMPLES 1000u /* 2 s at 500 Hz */

typedef struct {
    bool initialized;
    bool lead_off;
    int32_t batch[FIFO_WORDS];
    uint8_t batch_n;
    uint8_t batch_next;
    int64_t batch_first_us;
    ecg_fifo_clock_t clock;
    uint32_t lost_unreported;
    int32_t last_code;
    uint32_t same_code_run;
} ctx_t;

static ctx_t s_ctx;

static esp_err_t reg_write(uint8_t reg, uint32_t value)
{
    const uint8_t tx[4] = {(uint8_t)(reg << 1), (uint8_t)(value >> 16), (uint8_t)(value >> 8), (uint8_t)value};
    uint8_t rx[4];
    return synapse_spi_transfer(tx, rx, sizeof(tx));
}

static esp_err_t reg_read(uint8_t reg, uint32_t *value)
{
    const uint8_t tx[4] = {(uint8_t)((reg << 1) | 1u), 0, 0, 0};
    uint8_t rx[4] = {0};
    const esp_err_t err = synapse_spi_transfer(tx, rx, sizeof(tx));
    *value = ((uint32_t)rx[1] << 16) | ((uint32_t)rx[2] << 8) | rx[3];
    return err;
}

#define CHK(x) do { esp_err_t e_ = (x); if (e_ != ESP_OK) { \
    ESP_LOGE(TAG, "%s failed: %s", #x, esp_err_to_name(e_)); return e_; } } while (0)

/* A write is only trusted once read back: SPI has no acknowledge, so a loose wire writes into nothing. */
static esp_err_t write_verified(uint8_t reg, uint32_t value)
{
    uint32_t back = 0;
    CHK(reg_write(reg, value));
    CHK(reg_read(reg, &back));
    if (back != value) {
        ESP_LOGE(TAG, "register 0x%02X reads 0x%06lX after writing 0x%06lX", reg, (unsigned long)back,
                 (unsigned long)value);
        return ESP_ERR_INVALID_RESPONSE;
    }
    return ESP_OK;
}

static esp_err_t check_info(uint32_t *info)
{
    /* The first read after a reset is not valid (datasheet, INFO). */
    CHK(reg_read(REG_INFO, info));
    CHK(reg_read(REG_INFO, info));
    return (*info >> 20) == 0x5u ? ESP_OK : ESP_ERR_NOT_FOUND;
}

static esp_err_t configure(void)
{
    CHK(reg_write(REG_SW_RST, 0));
    vTaskDelay(pdMS_TO_TICKS(100));

    uint32_t info = 0;
    const esp_err_t id = check_info(&info);
    if (id != ESP_OK) {
        ESP_LOGE(TAG, "INFO reads 0x%06lX, expected 0x5xxxxx: no MAX30001/MAX30003 there", (unsigned long)info);
        return id;
    }
    CHK(write_verified(REG_CNFG_GEN, CNFG_GEN_VALUE));
    CHK(write_verified(REG_CNFG_EMUX, CNFG_EMUX_VALUE));
    CHK(write_verified(REG_CNFG_ECG, CNFG_ECG_VALUE));

    /* Without the PLL (a missing 32.768 kHz clock) the rate would be anything. PLLINT holds until
     * STATUS is read, so an old unlock shows once: ask again before giving up. */
    uint32_t status = STATUS_PLLINT;
    for (int i = 0; i < 10 && (status & STATUS_PLLINT); i++) {
        vTaskDelay(pdMS_TO_TICKS(20));
        CHK(reg_read(REG_STATUS, &status));
    }
    if (status & STATUS_PLLINT) {
        ESP_LOGE(TAG, "the PLL does not lock: check the 32.768 kHz clock of the board");
        return ESP_ERR_TIMEOUT;
    }
    return reg_write(REG_SYNCH, 0);
}

esp_err_t ecg_max3000x_init(const ecg_max3000x_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    synapse_spi_close(); /* re-init without a deinit */
    memset(&s_ctx, 0, sizeof(s_ctx));

    const synapse_spi_config_t spi = {
        .sclk_gpio = config->sclk_gpio,
        .mosi_gpio = config->mosi_gpio,
        .miso_gpio = config->miso_gpio,
        .cs_gpio = config->cs_gpio,
        .freq_hz = 4000000u, /* the part takes 12 MHz; breadboard wires do not */
    };
    CHK(synapse_spi_open(&spi));
    const esp_err_t err = configure();
    if (err != ESP_OK) {
        synapse_spi_close();
        return err;
    }
    s_ctx.initialized = true;
    ESP_LOGI(TAG, "MAX3000x ECG initialized (500 sps, gain 20, CS GPIO %d)", config->cs_gpio);
    return ESP_OK;
}

/* The data in the FIFO is gone or meaningless: empty it. The hole is counted from the time that
 * passed, when the next good burst arrives (ecg_fifo_clock.h). */
static esp_err_t drop_fifo(const char *why)
{
    (void)why; /* only the log uses it, and a build may compile the logs out */
    ESP_LOGW(TAG, "%s: FIFO reset", why);
    (void)reg_write(REG_FIFO_RST, 0);
    return ESP_ERR_INVALID_RESPONSE;
}

static esp_err_t read_burst(int64_t poll_us)
{
    uint32_t n = 0;
    bool all_zero = true;
    while (n < FIFO_WORDS) {
        uint32_t word = 0;
        const esp_err_t err = reg_read(REG_ECG_FIFO, &word);
        if (err != ESP_OK) {
            if (n == 0u) {
                return err;
            }
            break; /* keep the samples already taken out */
        }
        const uint32_t etag = (word >> 3) & 0x7u;
        if (etag == ETAG_EMPTY) {
            break;
        }
        if (etag == ETAG_OVERFLOW) {
            return drop_fifo("overflow (or a data line stuck high)");
        }
        if (etag > ETAG_FAST_EOF) {
            return drop_fifo("unknown sample tag");
        }
        all_zero = all_zero && word == 0u;
        const int32_t code = (int32_t)(word >> 6); /* 18 bits, two's complement */
        s_ctx.batch[n++] = code >= 0x20000 ? code - 0x40000 : code;
        if (etag == ETAG_VALID_EOF || etag == ETAG_FAST_EOF) {
            break; /* never read past the last sample (datasheet: possible data corruption) */
        }
    }
    if (n == 0u) {
        return ESP_ERR_NOT_FOUND;
    }
    if (n == FIFO_WORDS && all_zero) {
        /* A data line stuck low reads as "valid sample, 0" for ever: silence, not an ECG of zeros. */
        return drop_fifo("32 empty words (a data line stuck low)");
    }

    uint32_t status = 0;
    if (reg_read(REG_STATUS, &status) == ESP_OK) {
        s_ctx.lead_off = (status & STATUS_LDOFF) != 0u;
    }
    uint32_t lost = 0;
    s_ctx.batch_first_us = ecg_fifo_clock_burst(&s_ctx.clock, poll_us - ECG_MAX3000X_LATENCY_US, n,
                                                ECG_MAX3000X_PERIOD_US, &lost);
    s_ctx.lost_unreported += lost;
    s_ctx.batch_n = (uint8_t)n;
    return ESP_OK;
}

esp_err_t ecg_max3000x_read(sensor_sample_t *sample, void *user_ctx)
{
    (void)user_ctx;
    if (!s_ctx.initialized) {
        return ESP_ERR_INVALID_STATE;
    }
    if (s_ctx.batch_next >= s_ctx.batch_n) {
        s_ctx.batch_n = 0;
        s_ctx.batch_next = 0;
        const esp_err_t err = read_burst(sample->timestamp_us);
        if (err != ESP_OK) {
            return err;
        }
    }
    const uint8_t i = s_ctx.batch_next++;
    const int32_t code = s_ctx.batch[i];
    s_ctx.same_code_run = code == s_ctx.last_code ? s_ctx.same_code_run + 1u : 0u;
    s_ctx.last_code = code;
    sample->timestamp_us = s_ctx.batch_first_us + (int64_t)i * ECG_MAX3000X_PERIOD_US;
    sample->lsl_timestamp_us = sample->timestamp_us;
    sample->data.ecg.voltage_mv = (float)code * MV_PER_CODE;
    return ESP_OK;
}

bool ecg_max3000x_has_more(void *user_ctx)
{
    (void)user_ctx;
    return s_ctx.batch_next < s_ctx.batch_n;
}

uint32_t ecg_max3000x_take_lost(void *user_ctx)
{
    (void)user_ctx;
    const uint32_t lost = s_ctx.lost_unreported;
    s_ctx.lost_unreported = 0;
    return lost;
}

esp_err_t ecg_max3000x_deinit(void *user_ctx)
{
    (void)user_ctx;
    if (s_ctx.initialized) {
        (void)reg_write(REG_SW_RST, 0); /* the reset state is the low-power one: ECG off */
    }
    synapse_spi_close();
    s_ctx.initialized = false;
    return ESP_OK;
}

bool ecg_max3000x_is_lead_off(void *user_ctx)
{
    (void)user_ctx;
    return s_ctx.lead_off;
}

bool ecg_max3000x_is_signal_stuck(void *user_ctx)
{
    (void)user_ctx;
    return s_ctx.same_code_run >= STUCK_SAMPLES;
}

esp_err_t ecg_max3000x_self_test(char *detail, size_t len)
{
    if (!s_ctx.initialized) {
        snprintf(detail, len, "not initialised");
        return ESP_ERR_INVALID_STATE;
    }
    /* Only registers whose read has no side effect: the sensor task owns STATUS and the FIFO. */
    uint32_t info = 0, gen = 0, ecg = 0;
    esp_err_t err = reg_read(REG_INFO, &info);
    if (err == ESP_OK) {
        err = reg_read(REG_CNFG_GEN, &gen);
    }
    if (err == ESP_OK) {
        err = reg_read(REG_CNFG_ECG, &ecg);
    }
    if (err != ESP_OK) {
        snprintf(detail, len, "SPI: %s", esp_err_to_name(err));
        return err;
    }
    if ((info >> 20) != 0x5u || gen != CNFG_GEN_VALUE || ecg != CNFG_ECG_VALUE) {
        snprintf(detail, len, "INFO %06lX GEN %06lX ECG %06lX: not what init wrote", (unsigned long)info,
                 (unsigned long)gen, (unsigned long)ecg);
        return ESP_FAIL;
    }
    snprintf(detail, len, "INFO %06lX, configuration intact, lead-off %s", (unsigned long)info,
             s_ctx.lead_off ? "yes" : "no");
    return ESP_OK;
}
