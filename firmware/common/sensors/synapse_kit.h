#pragma once
/**
 * @file synapse_kit.h
 * @brief Which drivers this build uses: the only place that knows the two kits.
 *
 * CONFIG_SYNAPSE_KIT2 (variant band-kit2): MAX30001/MAX30003, MAX30101, ICM-42688-P.
 * Otherwise the G1 smoke kit: AD8232, MAX30102, ICM-20948. The PPG driver is the same file for both.
 */
#include "sdkconfig.h"
#include "ppg_max30102.h"

#if defined(CONFIG_SYNAPSE_KIT2)
#include "ecg_max3000x.h"
#include "imu_icm42688.h"
#define ECG_DRV(fn) ecg_max3000x_##fn
#define IMU_DRV(fn) imu_icm42688_##fn
#define SYNAPSE_ECG_NAME "ECG_MAX3000X"
#define SYNAPSE_PPG_NAME "PPG_MAX30101"
#define SYNAPSE_IMU_NAME "IMU_ICM42688"
#else
#include "ecg_ad8232.h"
#include "imu_icm20948.h"
#define ECG_DRV(fn) ecg_ad8232_##fn
#define IMU_DRV(fn) imu_icm20948_##fn
#define SYNAPSE_ECG_NAME "ECG_AD8232"
#define SYNAPSE_PPG_NAME "PPG_MAX30102"
#define SYNAPSE_IMU_NAME "IMU_ICM20948"
#endif
