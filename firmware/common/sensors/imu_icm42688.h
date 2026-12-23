#pragma once
/**
 * @file imu_icm42688.h
 * @brief ICM-42688-P accelerometer and gyroscope (Kit 2.0). No magnetometer: mx, my, mz stay 0 and the
 * band does not send the MAG stream.
 *
 * Register facts: TDK DS-000347 rev 1.8. Beware of parts sold under this name with another register
 * map: WHO_AM_I must read 0x47, and init refuses anything else.
 * Compiled and tested on the host against a simulated chip; never run on a real one.
 */
#include "imu_icm20948.h" /* the configuration is the same: bus, ranges, poll rate, biases */

#ifdef __cplusplus
extern "C" {
#endif

typedef imu_icm20948_config_t imu_icm42688_config_t;

esp_err_t imu_icm42688_init(const imu_icm42688_config_t *config);
esp_err_t imu_icm42688_read(sensor_sample_t *sample, void *user_ctx);
/** Polls that failed on the bus since the last call (the call resets the count). */
uint32_t imu_icm42688_take_lost(void *user_ctx);
esp_err_t imu_icm42688_deinit(void *user_ctx);
/** WHO_AM_I, then |accel| ~ 1 g and the gyro near zero with the band still on the bench. */
esp_err_t imu_icm42688_self_test(char *detail, size_t detail_len);

#ifdef __cplusplus
}
#endif
