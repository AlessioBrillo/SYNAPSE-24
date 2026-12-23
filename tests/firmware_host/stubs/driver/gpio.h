/* Host stub for driver/gpio.h: the drivers under test configure an optional interrupt pin only. */
#ifndef STUB_DRIVER_GPIO_H
#define STUB_DRIVER_GPIO_H
#include <stdint.h>
#include "esp_err.h"
typedef struct {
    uint64_t pin_bit_mask;
    int mode;
    int pull_up_en;
    int pull_down_en;
    int intr_type;
} gpio_config_t;
#define GPIO_MODE_INPUT 1
#define GPIO_PULLUP_ENABLE 1
#define GPIO_INTR_NEGEDGE 2
static inline esp_err_t gpio_config(const gpio_config_t *c) { (void)c; return ESP_OK; }
#endif
