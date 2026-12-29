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
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include "esp_err.h"
#include "synapse_i2c.h"
#include "sensor_scheduler.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The I2C bus is owned by synapse_i2c (shared with PPG and INA219): init takes a reference,
 * deinit or a failed init gives it back. */
typedef struct {
    int i2c_port;           /* 0 or 1 */
    int i2c_addr;           /* 0x68 (AD0 low) */
    int gpio_int;           /* -1 if not used */
    int sda_gpio_num;       /* < 0: SYNAPSE_I2C_DEFAULT_SDA_GPIO */
    int scl_gpio_num;       /* < 0: SYNAPSE_I2C_DEFAULT_SCL_GPIO */
    uint32_t i2c_freq_hz;   /* 0: SYNAPSE_I2C_DEFAULT_FREQ_HZ */
    int accel_fsr_g;        /* 2, 4, 8, 16 */
    int gyro_fsr_dps;       /* 250, 500, 1000, 2000 */
    int accel_odr_hz;       /* the rate of the poll */
    int gyro_odr_hz;
    /* Per-unit biases from the calibration record. Zero means no correction. */
    int16_t accel_bias_mg[3];
    int16_t gyro_bias_mdps[3];
} imu_icm42688_config_t;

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
