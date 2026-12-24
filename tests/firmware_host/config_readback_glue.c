/* The production readback writer with distinct values, for tests/test_firmware_config_parser_host.py. */
#include "../../firmware/esp32_band/config/synapse_config_readback.h"

/* longest: every value as wide as the firmware can make it; else short, distinct values. */
int config_readback_host_write(char *buf, size_t cap, int longest)
{
    const synapse_config_readback_t normal = {
        "1.0.0", "band-kit2", 2000, 31, 32, 1000, 1, 0, {-1, 2, -3}, {4, -5, 6},
        "SYN-A1B2C3D4E5F6", "nvs", "2026-12-24", "A. Brillo", "DMM-17", "1.0.0", 100, 7,
        500, 50, 51, 8, -1, 87, 9, 3, 11, 104, 12, 501, 101, 102, 13, 14, 15, 400000, 10, 64, 103, 16};
    const synapse_config_readback_t wide = {
        "1.0.0-product-x", "band-bench-ad0-x", 1000000, 255, 255, 10000, 255, 1,
        {-2000, -2000, -2000}, {-20000, -20000, -20000},
        "SYN-A1B2C3D4E5F6789", "defaults", "2026-12-24-xxxx", "ooooooooooooooo",
        "iiiiiiiiiiiiiiiiiiiiiii", "fffffffffffffff", 10000, -32768,
        500, 3200, 1125, 9, -1, 127, 7, 3, 3, 127, 16, 2000, 1125, 1125, 1, 48, 48, 1000000, 48, 127, 1000, 1};
    return synapse_config_readback_write(buf, cap, longest ? &wide : &normal) ? 1 : 0;
}
