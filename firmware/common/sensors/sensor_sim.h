#pragma once
/**
 * @file sensor_sim.h
 * @brief Sensors that are not there: a known signal for a board alone (CONFIG_SYNAPSE_SENSOR_SIM).
 *
 * The same functions as the Kit 2.0 drivers, picked by synapse_kit.h. Everything after them (scheduler,
 * queue, radio, hosts) is the real firmware. The answer is known: SENSOR_SIM_BPM in the ECG, red,
 * infrared and green, a band lying still with +1 g on Z. Nothing here measures anything: the hosts
 * refuse the variant band-sim as evidence.
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "ecg_max3000x.h"
#include "esp_err.h"
#include "imu_icm42688.h"
#include "ppg_max30102.h"
#include "sensor_scheduler.h"

#ifdef __cplusplus
extern "C" {
#endif

#define SENSOR_SIM_BPM 75

typedef ecg_max3000x_config_t sim_ecg_config_t; /* same fields, not read */
typedef imu_icm42688_config_t sim_imu_config_t;

esp_err_t sim_ecg_init(const sim_ecg_config_t *config);
esp_err_t sim_ecg_read(sensor_sample_t *sample, void *user_ctx);
bool sim_ecg_has_more(void *user_ctx);
uint32_t sim_ecg_take_lost(void *user_ctx);
esp_err_t sim_ecg_deinit(void *user_ctx);
bool sim_ecg_is_lead_off(void *user_ctx);
bool sim_ecg_is_signal_stuck(void *user_ctx);
esp_err_t sim_ecg_self_test(char *detail, size_t len);

esp_err_t sim_ppg_init(const ppg_max30102_config_t *config);
esp_err_t sim_ppg_read(sensor_sample_t *sample, void *user_ctx);
bool sim_ppg_has_more(void *user_ctx);
uint32_t sim_ppg_take_lost(void *user_ctx);
uint32_t sim_ppg_skipped_samples(void);
esp_err_t sim_ppg_deinit(void *user_ctx);
esp_err_t sim_ppg_get_sqi(ppg_sqi_result_t *result);
esp_err_t sim_ppg_self_test(char *detail, size_t len);

esp_err_t sim_imu_init(const sim_imu_config_t *config);
esp_err_t sim_imu_read(sensor_sample_t *sample, void *user_ctx);
uint32_t sim_imu_take_lost(void *user_ctx);
esp_err_t sim_imu_deinit(void *user_ctx);
esp_err_t sim_imu_self_test(char *detail, size_t len);

#ifdef __cplusplus
}
#endif
