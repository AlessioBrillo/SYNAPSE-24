/**
 * @file synapse_link_security.h
 * @brief Contract 2.6 link_security: everything in the two Synapse services needs an encrypted link.
 *
 * Heart Rate, Battery and Device Information stay open: any app may use the band as a strap.
 */
#ifndef SYNAPSE_LINK_SECURITY_H
#define SYNAPSE_LINK_SECURITY_H

#include <stdbool.h>
#include <stdint.h>
#include "sdkconfig.h"

#if defined(CONFIG_SYNAPSE_BLE_ENCRYPTION)
#define SYNAPSE_READ_ENC BLE_GATT_CHR_F_READ_ENC
#define SYNAPSE_WRITE_ENC BLE_GATT_CHR_F_WRITE_ENC
#define SYNAPSE_NOTIFY_ENC BLE_GATT_CHR_F_NOTIFY_INDICATE_ENC  /* the subscription needs it */
#else
#define SYNAPSE_READ_ENC 0
#define SYNAPSE_WRITE_ENC 0
#define SYNAPSE_NOTIFY_ENC 0
#endif

/** How long the BOOT button is held, with the band running, to forget every paired phone. */
#define SYNAPSE_FORGET_HOLD_US 5000000LL

/** True once per press, when the button has been down for the whole hold time. */
static inline bool synapse_forget_held(int64_t *down_since_us, bool down, int64_t now_us) {
    if (!down) {
        *down_since_us = 0;
        return false;
    }
    if (*down_since_us == 0) *down_since_us = now_us;
    if (*down_since_us < 0 || now_us - *down_since_us < SYNAPSE_FORGET_HOLD_US) return false;
    *down_since_us = -1;  // reported: wait for the release
    return true;
}

#endif
