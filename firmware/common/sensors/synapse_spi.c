/**
 * @file synapse_spi.c
 * @brief ESP-IDF side of synapse_spi.h.
 */
#include "synapse_spi.h"

#include <stdbool.h>
#include <string.h>
#include "driver/spi_master.h"

#define SYNAPSE_SPI_HOST SPI2_HOST

static spi_device_handle_t s_dev;
static bool s_bus_up;

esp_err_t synapse_spi_open(const synapse_spi_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_bus_up) {
        return ESP_ERR_INVALID_STATE;
    }
    const spi_bus_config_t bus = {
        .mosi_io_num = config->mosi_gpio,
        .miso_io_num = config->miso_gpio,
        .sclk_io_num = config->sclk_gpio,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
    };
    esp_err_t err = spi_bus_initialize(SYNAPSE_SPI_HOST, &bus, SPI_DMA_DISABLED);
    if (err != ESP_OK) {
        return err;
    }
    const spi_device_interface_config_t dev = {
        .mode = 0,
        .clock_speed_hz = (int)config->freq_hz,
        .spics_io_num = config->cs_gpio,
        .queue_size = 1,
    };
    err = spi_bus_add_device(SYNAPSE_SPI_HOST, &dev, &s_dev);
    if (err != ESP_OK) {
        (void)spi_bus_free(SYNAPSE_SPI_HOST);
        return err;
    }
    s_bus_up = true;
    return ESP_OK;
}

esp_err_t synapse_spi_transfer(const uint8_t *tx, uint8_t *rx, size_t len)
{
    if (!s_bus_up) {
        return ESP_ERR_INVALID_STATE;
    }
    if (tx == NULL || rx == NULL || len == 0u || len > 4u) {
        return ESP_ERR_INVALID_ARG;
    }
    spi_transaction_t t = {
        .flags = SPI_TRANS_USE_TXDATA | SPI_TRANS_USE_RXDATA,
        .length = len * 8u,
    };
    memcpy(t.tx_data, tx, len);
    const esp_err_t err = spi_device_polling_transmit(s_dev, &t);
    if (err == ESP_OK) {
        memcpy(rx, t.rx_data, len);
    }
    return err;
}

void synapse_spi_close(void)
{
    if (!s_bus_up) {
        return;
    }
    (void)spi_bus_remove_device(s_dev);
    (void)spi_bus_free(SYNAPSE_SPI_HOST);
    s_dev = NULL;
    s_bus_up = false;
}
