/**
 * @file ubx_cfg.h
 * @brief UBX framing and the CFG-VALSET the MAX-M10S needs, as pure functions (host-tested).
 *
 * u-blox M10 firmware configures through UBX-CFG-VALSET (0x06 0x8A) key/value pairs: the legacy
 * UBX-CFG-MSG / CFG-RATE / CFG-PRT messages the driver used to send are not supported on M10
 * (u-blox M10 SPG 5.10 interface description), so NAV-PVT was never enabled.
 */
#ifndef UBX_CFG_H
#define UBX_CFG_H

#include <stddef.h>
#include <stdint.h>

#define UBX_CFG_VALSET_ID 0x8Au
#define UBX_M10_DEFAULT_BAUD 9600u  /* UART1 after a power cycle */
#define UBX_M10_VALSET_BYTES 36u    /* 6 header + 28 payload + 2 checksum */

/* Configuration keys (interface description, "Configuration items"). */
#define UBX_KEY_UART1_BAUDRATE 0x40520001u        /* U4 */
#define UBX_KEY_UART1OUTPROT_NMEA 0x10740002u     /* L (1 byte) */
#define UBX_KEY_MSGOUT_NAV_PVT_UART1 0x20910007u  /* U1: output rate per navigation solution */
#define UBX_KEY_RATE_MEAS 0x30210001u             /* U2: ms */

/** 8-bit Fletcher checksum over class, id, length and payload. */
static inline void ubx_checksum(const uint8_t *data, size_t len, uint8_t *ck_a, uint8_t *ck_b)
{
    uint8_t a = 0, b = 0;
    for (size_t i = 0; i < len; i++) {
        a = (uint8_t)(a + data[i]);
        b = (uint8_t)(b + a);
    }
    *ck_a = a;
    *ck_b = b;
}

static inline size_t ubx_put_key(uint8_t *p, uint32_t key, uint32_t value)
{
    const size_t size = ((key >> 28) & 0x7u) == 1u || ((key >> 28) & 0x7u) == 2u ? 1u
                        : ((key >> 28) & 0x7u) == 3u                             ? 2u
                                                                                 : 4u;
    for (int i = 0; i < 4; i++) p[i] = (uint8_t)(key >> (8 * i));
    for (size_t i = 0; i < size; i++) p[4 + i] = (uint8_t)(value >> (8 * i));
    return 4u + size;
}

/**
 * The whole UBX-CFG-VALSET frame (sync to checksum) that sets, in RAM only: NMEA off on UART1,
 * NAV-PVT on UART1 every solution, a 1000 ms measurement period, and UART1 at @p baud. RAM only:
 * a power cycle returns the module to its 9600 baud default, which is where the band starts.
 * @return the frame length (UBX_M10_VALSET_BYTES); @p out must hold at least that many.
 */
static inline size_t ubx_build_m10_valset(uint32_t baud, uint8_t *out)
{
    uint8_t *p = out + 6;
    size_t n = 0;
    p[n++] = 0x00;  /* version */
    p[n++] = 0x01;  /* layers: RAM */
    p[n++] = 0x00;  /* reserved */
    p[n++] = 0x00;
    n += ubx_put_key(p + n, UBX_KEY_UART1OUTPROT_NMEA, 0);
    n += ubx_put_key(p + n, UBX_KEY_MSGOUT_NAV_PVT_UART1, 1);
    n += ubx_put_key(p + n, UBX_KEY_RATE_MEAS, 1000);
    n += ubx_put_key(p + n, UBX_KEY_UART1_BAUDRATE, baud);  /* last: the reply comes at the new rate */
    out[0] = 0xB5;
    out[1] = 0x62;
    out[2] = 0x06;
    out[3] = UBX_CFG_VALSET_ID;
    out[4] = (uint8_t)(n & 0xFFu);
    out[5] = (uint8_t)(n >> 8);
    ubx_checksum(out + 2, 4 + n, &out[6 + n], &out[7 + n]);
    return 8 + n;
}

#endif /* UBX_CFG_H */
