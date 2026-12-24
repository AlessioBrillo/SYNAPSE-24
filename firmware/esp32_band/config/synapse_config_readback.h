/**
 * @file synapse_config_readback.h
 * @brief The device-config readback as it travels: one JSON object of at most 512 bytes.
 *
 * 512 bytes is the longest value an ATT attribute may have (Bluetooth Core, Vol 3 Part F 3.2.9). The
 * first format spelled every key out and took 626 bytes before any value: a client that stops at the
 * limit reads half an object. So the per-unit fields have two-letter keys and the fixed hardware
 * values travel by position in "hw". The host puts the names back in one place
 * (src/synapse24/hardware/device_config.py); a change here is a new "v" and a change there.
 *
 * Pure C: the firmware and tests/test_firmware_config_parser_host.py compile this same file.
 */
#ifndef SYNAPSE_CONFIG_READBACK_H
#define SYNAPSE_CONFIG_READBACK_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define SYNAPSE_CONFIG_READBACK_MAX 512u

/* The field names are the names the host uses. */
typedef struct {
    const char *fw;
    const char *build_variant;
    unsigned ecg_gain_x100, ppg_led_red, ppg_led_ir, battery_mah, feature_rate_hz, pending_reboot;
    int accel_bias_mg[3];
    int gyro_bias_mdps[3];
    const char *cal_serial;
    const char *cal_state;
    const char *cal_date;
    const char *cal_operator;
    const char *cal_instrument;
    const char *cal_fw_version;
    unsigned cal_uncertainty_pct_x100;
    int cal_noise_std_uv_x10;
    /* "hw", in this order */
    unsigned ecg_hz, ppg_hz, imu_hz;
    int ecg_adc_ch, ecg_lead_off;
    unsigned ppg_addr, ppg_sr, ppg_pw, ppg_adc, imu_addr;
    int accel_g, gyro_dps;
    unsigned accel_hz, gyro_hz;
    int i2c_port, i2c_sda, i2c_scl;
    unsigned i2c_hz, sync_gpio, ina_addr, ina_shunt, power_profile;
} synapse_config_readback_t;

/** Write the object into @p buf (at least SYNAPSE_CONFIG_READBACK_MAX + 1 bytes). False: it does not
 *  fit, and @p buf holds an error object instead of a truncated one. */
static inline bool synapse_config_readback_write(char *buf, size_t cap, const synapse_config_readback_t *r)
{
    const int n = snprintf(
        buf, cap,
        "{\"v\":2,\"fw\":\"%s\",\"bv\":\"%s\",\"ga\":%u,\"lr\":%u,\"li\":%u,\"ba\":%u,\"fr\":%u,\"pr\":%u,"
        "\"ab\":[%d,%d,%d],\"gb\":[%d,%d,%d],"
        "\"cs\":\"%s\",\"ct\":\"%s\",\"cd\":\"%s\",\"co\":\"%s\",\"ci\":\"%s\",\"cf\":\"%s\",\"cu\":%u,\"cn\":%d,"
        "\"hw\":[%u,%u,%u,%d,%d,%u,%u,%u,%u,%u,%d,%d,%u,%u,%d,%d,%d,%u,%u,%u,%u,%u]}",
        r->fw, r->build_variant, r->ecg_gain_x100, r->ppg_led_red, r->ppg_led_ir, r->battery_mah,
        r->feature_rate_hz, r->pending_reboot, r->accel_bias_mg[0], r->accel_bias_mg[1],
        r->accel_bias_mg[2], r->gyro_bias_mdps[0], r->gyro_bias_mdps[1], r->gyro_bias_mdps[2],
        r->cal_serial, r->cal_state, r->cal_date, r->cal_operator, r->cal_instrument, r->cal_fw_version,
        r->cal_uncertainty_pct_x100, r->cal_noise_std_uv_x10, r->ecg_hz, r->ppg_hz, r->imu_hz,
        r->ecg_adc_ch, r->ecg_lead_off, r->ppg_addr, r->ppg_sr, r->ppg_pw, r->ppg_adc, r->imu_addr,
        r->accel_g, r->gyro_dps, r->accel_hz, r->gyro_hz, r->i2c_port, r->i2c_sda, r->i2c_scl, r->i2c_hz,
        r->sync_gpio, r->ina_addr, r->ina_shunt, r->power_profile);
    if (n < 0 || (size_t)n >= cap || (unsigned)n > SYNAPSE_CONFIG_READBACK_MAX) {
        (void)snprintf(buf, cap, "{\"v\":2,\"error\":\"readback_too_long\"}");
        return false;
    }
    return true;
}

#endif /* SYNAPSE_CONFIG_READBACK_H */
