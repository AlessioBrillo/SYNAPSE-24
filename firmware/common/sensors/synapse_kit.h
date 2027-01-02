#pragma once
/**
 * @file synapse_kit.h
 * @brief Which drivers this build uses: the only place that knows.
 *
 * The band: MAX30001/MAX30003, MAX30101, ICM-42688-P.
 * CONFIG_SYNAPSE_SENSOR_SIM (variant band-sim): no sensors, a known signal (sensor_sim.h).
 */
#include "sdkconfig.h"
#include "ppg_max30102.h"

#if defined(CONFIG_SYNAPSE_SENSOR_SIM)
#include "sensor_sim.h"
#define ECG_DRV(fn) sim_ecg_##fn
#define PPG_DRV(fn) sim_ppg_##fn
#define IMU_DRV(fn) sim_imu_##fn
#define SYNAPSE_ECG_NAME "ECG_SIM"
#define SYNAPSE_PPG_NAME "PPG_SIM"
#define SYNAPSE_IMU_NAME "IMU_SIM"
#else
#include "ecg_max3000x.h"
#include "imu_icm42688.h"
#define ECG_DRV(fn) ecg_max3000x_##fn
#define PPG_DRV(fn) ppg_max30102_##fn
#define IMU_DRV(fn) imu_icm42688_##fn
#define SYNAPSE_ECG_NAME "ECG_MAX3000X"
#define SYNAPSE_PPG_NAME "PPG_MAX30101"
#define SYNAPSE_IMU_NAME "IMU_ICM42688"
#endif
