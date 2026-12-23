/**
 * @file ecg_fifo_clock.h
 * @brief Sample times of a FIFO filled by the sensor's own clock. Pure C, no ESP-IDF.
 *
 * The samples are evenly spaced by the front end's crystal; only the moment the FIFO is READ is
 * known on the band's clock, and that moment jitters with the BLE stack. Stamping each burst from
 * its read time would put that jitter back into the R-R intervals, which is what the hardware
 * sampling clock is there to remove. So the timeline is counted (previous + period) and pulled
 * towards the read times slowly: 1/32 of the difference per burst follows a crystal that is off by
 * tens of ppm and lets through a few tens of microseconds of a 2 ms jitter.
 *
 * A read that finds the timeline more than ECG_CLOCK_GAP_PERIODS behind means samples were lost (an
 * overflow, a dead bus): the clock jumps by a whole number of periods and says how many.
 *
 * The PPG driver uses it too: its part also samples on its own oscillator.
 */
#ifndef ECG_FIFO_CLOCK_H
#define ECG_FIFO_CLOCK_H

#include <stdbool.h>
#include <stdint.h>

#define ECG_CLOCK_GAP_PERIODS 8
#define ECG_CLOCK_PULL        32

typedef struct {
    int64_t last_us; /* time of the newest sample handed out */
    bool valid;      /* false until the first burst */
} ecg_fifo_clock_t;

/**
 * Time of the OLDEST sample of a burst of @p count whose newest sample was taken at about
 * @p newest_us; the others follow at @p period_us. @p lost: samples missing before this burst.
 */
static inline int64_t ecg_fifo_clock_burst(ecg_fifo_clock_t *c, int64_t newest_us, uint32_t count,
                                           uint32_t period_us, uint32_t *lost)
{
    const int64_t period = (int64_t)period_us;
    int64_t first = newest_us - ((int64_t)count - 1) * period;
    *lost = 0u;
    if (c->valid) {
        const int64_t predicted = c->last_us + period;
        const int64_t err = first - predicted;
        if (err > ECG_CLOCK_GAP_PERIODS * period) {
            *lost = (uint32_t)((err + period / 2) / period);
            first = predicted + (int64_t)*lost * period;
        } else {
            first = predicted + err / ECG_CLOCK_PULL;
            if (first <= c->last_us) { /* never step back: the research service refuses it as stale */
                first = c->last_us + 1;
            }
        }
    }
    c->last_us = first + ((int64_t)count - 1) * period;
    c->valid = true;
    return first;
}

#endif /* ECG_FIFO_CLOCK_H */
