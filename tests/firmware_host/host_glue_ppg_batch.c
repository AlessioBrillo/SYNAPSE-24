/* Host wrappers over firmware/common/sensors/ppg_fifo_batch.h (static inline there). */
#include <stdint.h>

#include "ppg_fifo_batch.h"

uint32_t host_ppg_period_us(uint8_t code) { return ppg_period_us_from_code(code); }
uint32_t host_ppg_batch_max(void) { return PPG_BATCH_MAX; }
int64_t host_ppg_batch_monotonic(int64_t ts_us, int64_t last_us)
{
    return ppg_batch_monotonic_us(ts_us, last_us);
}
