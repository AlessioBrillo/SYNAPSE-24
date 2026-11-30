/**
 * @file synapse_ota.h
 * @brief OTA verification and rollback chain (native esp_ota_ops).
 *
 * This is the verification/rollback chain required by PDR-01 only. It does NOT
 * transfer images: BLE/remote delivery is a later, separately gated step after
 * G1 and after PDR-02/PDR-06 are decided. The product image still compiles
 * FEATURE_OTA=n.
 *
 * A candidate image must be checked with synapse_ota_verify_bundle() before it
 * is written. An accepted image stays ESP_OTA_IMG_PENDING_VERIFY until the
 * application explicitly calls synapse_ota_confirm() after its own health
 * criterion (sensors initialised, no ring overflow, N seconds stable). Nothing
 * is marked valid on boot. Three boots without confirmation roll back to the
 * previous image.
 */

#ifndef SYNAPSE_OTA_H
#define SYNAPSE_OTA_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_ota_ops.h"  // ESP_ERR_OTA_BASE for the module's error codes.

#ifdef __cplusplus
extern "C" {
#endif

/** Bundle header/signature is malformed or inconsistent. */
#define SYNAPSE_OTA_ERR_MALFORMED (ESP_ERR_OTA_BASE + 0x20)
/** Bundle key id does not match the key pinned in synapse_ota_pubkey.h. */
#define SYNAPSE_OTA_ERR_KEY_MISMATCH (ESP_ERR_OTA_BASE + 0x21)
/** Ed25519 signature over the bundle header and image is invalid. */
#define SYNAPSE_OTA_ERR_SIGNATURE (ESP_ERR_OTA_BASE + 0x22)
/** Maximum number of unconfirmed boots before rolling back. */
#define SYNAPSE_OTA_MAX_FAILED_BOOTS 3U

/**
 * @brief Initialise rollback bookkeeping; never confirms a pending image.
 *
 * Reads the running partition state with native esp_ota_ops. If an image is
 * pending verification, count this boot (the counter lives in RTC memory so a
 * watchdog/software reset cannot reset it) and roll back after three strikes.
 */
esp_err_t synapse_ota_init(void);

/**
 * @brief Confirm the running image after the application's health criterion.
 *
 * Only the application knows when sensors are up, the ring is not overflowing
 * and the image has been stable for long enough. Calling this early, e.g.
 * unconditionally on boot, defeats rollback. Idempotent: returns ESP_OK when
 * no image is pending.
 */
esp_err_t synapse_ota_confirm(void);

/** @brief True while the running image still needs application confirmation. */
bool synapse_ota_is_pending_verify(void);

/** @brief Number of unconfirmed boots of the pending image (0..3). */
uint8_t synapse_ota_boot_attempts(void);

/**
 * @brief Verify a signed v1 bundle before its image may be written/accepted.
 *
 * Checks the format (exact length, magic, version, algorithm, reserved bytes),
 * pins the key id and verifies the Ed25519 signature over the domain-separated
 * header and image. On success ``*image`` points inside ``bundle`` and
 * ``*image_len`` is the raw image length. A bad image is never marked valid.
 */
esp_err_t synapse_ota_verify_bundle(const uint8_t *bundle, size_t bundle_len, const uint8_t **image, size_t *image_len);

/**
 * @brief Transfer tick, deliberately inert in this slice.
 *
 * The image transfer path is a later, separately gated step; keep the call in
 * app_main so the future transport has a hook without enabling a stub path.
 */
void synapse_ota_process(void);

#ifdef __cplusplus
}
#endif

#endif /* SYNAPSE_OTA_H */
