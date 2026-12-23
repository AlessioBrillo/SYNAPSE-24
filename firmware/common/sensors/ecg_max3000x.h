#pragma once
/**
 * @file ecg_max3000x.h
 * @brief MAX30001 / MAX30003 ECG front end over SPI (Kit 2.0).
 *
 * Both parts share the ECG channel and its registers; the MAX30001 adds bio-impedance, which this
 * driver leaves off. Register facts: MAX30001 datasheet (Maxim, tables 4, 11-12, 24-33, 47-48).
 * 500 samples/s is a native rate (FMSTR = 01), so the ECG stream of the contract does not change.
 * Compiled and tested on the host against a simulated chip; never run on a real one.
 */
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "sensor_scheduler.h"

#ifdef __cplusplus
extern "C" {
#endif

/** The FIFO holds 32 samples = 64 ms. Polling every 20 ms finds about 10 and leaves 44 ms of slack. */
#define ECG_MAX3000X_POLL_HZ   50
#define ECG_MAX3000X_PERIOD_US 2000u
/** Input-to-FIFO delay at 500 sps with the low-pass filter on: 1034 / 32000 s (table 4). */
#define ECG_MAX3000X_LATENCY_US 32313

typedef struct {
    int sclk_gpio;
    int mosi_gpio;
    int miso_gpio;
    int cs_gpio;
} ecg_max3000x_config_t;

esp_err_t ecg_max3000x_init(const ecg_max3000x_config_t *config);
/** One sample per call; ESP_ERR_NOT_FOUND = nothing new. The stamp is the instant at the electrodes. */
esp_err_t ecg_max3000x_read(sensor_sample_t *sample, void *user_ctx);
/** More samples of the burst read by the last call are waiting (scheduler hook). */
bool ecg_max3000x_has_more(void *user_ctx);
/** Samples lost since the last call (the call resets it); the scheduler makes them a sequence hole. */
uint32_t ecg_max3000x_take_lost(void *user_ctx);
esp_err_t ecg_max3000x_deinit(void *user_ctx);
/** DC lead-off: a current of 10 nA pushes an open electrode out of the comparator window. */
bool ecg_max3000x_is_lead_off(void *user_ctx);
/** The same code for 2 s: a front end that answers but does not convert. Reported only. */
bool ecg_max3000x_is_signal_stuck(void *user_ctx);
/** The chip answers and its configuration is what init wrote. Runs next to the stream. */
esp_err_t ecg_max3000x_self_test(char *detail, size_t detail_len);

#ifdef __cplusplus
}
#endif
