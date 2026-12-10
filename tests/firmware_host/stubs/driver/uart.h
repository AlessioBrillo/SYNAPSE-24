/* driver/uart.h stub for the host compile gate: the calls the factory shell makes. */
#ifndef DRIVER_UART_H_STUB
#define DRIVER_UART_H_STUB

#include "esp_err.h"

typedef int uart_port_t;

static inline esp_err_t uart_driver_install(uart_port_t port, int rx_size, int tx_size,
                                            int queue_size, void *queue, int intr_flags) {
    (void)port, (void)rx_size, (void)tx_size, (void)queue_size, (void)queue, (void)intr_flags;
    return ESP_OK;
}

#endif /* DRIVER_UART_H_STUB */
