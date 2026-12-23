#pragma once
/**
 * @file synapse_spi.h
 * @brief One device on one SPI bus (the MAX30001/MAX30003 ECG front end of Kit 2.0).
 *
 * Same idea as synapse_i2c.h: the driver only sees this header, so the host tests drive it against
 * a simulated chip and the ESP-IDF API stays in one file.
 */
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int sclk_gpio;
    int mosi_gpio;
    int miso_gpio;
    int cs_gpio;
    uint32_t freq_hz;
} synapse_spi_config_t;

/** Create the bus and its one device (SPI mode 0). ESP_ERR_INVALID_STATE when already open. */
esp_err_t synapse_spi_open(const synapse_spi_config_t *config);
/** Full-duplex transfer of `len` bytes (at most 4: one command byte and a 24-bit word). */
esp_err_t synapse_spi_transfer(const uint8_t *tx, uint8_t *rx, size_t len);
/** Remove the device and the bus. Safe when not open. */
void synapse_spi_close(void);

#ifdef __cplusplus
}
#endif
