/**
 * @file ppg_fifo_batch.h
 * @brief Period and order of the samples of a MAX30102 FIFO burst. Pure C, no ESP-IDF.
 *
 * Every sample of a burst is forwarded, with the time ecg_fifo_clock.h gives it. Compiled and run on
 * the host (tests/firmware_host/host_glue_ppg_batch.c).
 */
#ifndef PPG_FIFO_BATCH_H
#define PPG_FIFO_BATCH_H

#include <stdint.h>

/** The FIFO holds 32 samples. */
#define PPG_BATCH_MAX 32u

/** MAX30102 SPO2_SR code (SPO2_CONFIG bits 4:2) -> microseconds between samples; 0 for a bad code. */
static inline uint32_t ppg_period_us_from_code(uint8_t code)
{
    static const uint16_t hz[8] = {50u, 100u, 200u, 400u, 800u, 1000u, 1600u, 3200u};
    return code < 8u ? (uint32_t)(1000000u / hz[code]) : 0u;
}

/**
 * Timestamp that never steps back: when the timeline is anchored again after a loss, the oldest sample
 * of the new burst can land before the newest one already sent, and the research service refuses such
 * a sample as stale. Moving it to just after @p last_us keeps the data and the order.
 */
static inline int64_t ppg_batch_monotonic_us(int64_t ts_us, int64_t last_us)
{
    return ts_us > last_us ? ts_us : last_us + 1;
}

#endif /* PPG_FIFO_BATCH_H */
