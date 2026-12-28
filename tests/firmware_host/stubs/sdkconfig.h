/* Host stub for sdkconfig.h: the ESP-IDF generated configuration.
 *
 * The build host has no ESP-IDF configuration, so the Kconfig symbols are
 * empty here. The gates that need a symbol define it on the compiler command
 * line (e.g. -DCONFIG_SYNAPSE_FEATURE_FIT_STORAGE=1), which is what the
 * firmware sees when the symbol is enabled.
 */

#ifndef STUB_SDKCONFIG_H
#define STUB_SDKCONFIG_H

/* The boot log prints the compiled variant; host gates have no Kconfig. */
#define CONFIG_SYNAPSE_BUILD_VARIANT "host"

/* The console UART the factory shell reads (UART0 on the DevKitC-1). */
#define CONFIG_ESP_CONSOLE_UART_NUM 0

/* On in every image (Kconfig default); the gates check the encrypted tables. */
#define CONFIG_SYNAPSE_BLE_ENCRYPTION 1

#endif /* STUB_SDKCONFIG_H */
