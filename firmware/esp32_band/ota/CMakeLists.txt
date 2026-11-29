idf_component_register(SRCS "synapse_ota.c"
                    INCLUDE_DIRS "."
                    # The Ed25519 verifier uses mbedTLS bignum/SHA primitives;
                    # without this dependency the headers are not on the
                    # component include path and firmware-band cannot build.
                    REQUIRES app_update esp_https_ota mbedtls
                    PRIV_REQUIRES)
