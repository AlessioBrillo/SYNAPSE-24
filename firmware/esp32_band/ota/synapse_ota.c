/**
 * @file synapse_ota.c
 * @brief Native esp_ota_ops rollback plus Ed25519 bundle verification (PDR-01).
 *
 * Scope: verification and rollback only. No BLE/remote transfer is implemented
 * here; that is a later, separately gated step after G1 and after PDR-02/PDR-06
 * are decided, and the product image still compiles FEATURE_OTA=n.
 *
 * ESP-IDF 5.5.5 ships mbedTLS 3.6 without an EdDSA PSA/PKE backend, so the
 * small RFC 8032 verifier below uses mbedTLS bignum + SHA-512 primitives
 * directly. Nothing here is a signing key store: only the public half from the
 * generated synapse_ota_pubkey.h is present on the device.
 */

#include <stdint.h>
#include <string.h>

#include "esp_attr.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "mbedtls/bignum.h"
#include "mbedtls/sha256.h"
#include "mbedtls/sha512.h"
#include "synapse_ota.h"
#include "synapse_ota_pubkey.h"

#if !defined(MBEDTLS_BIGNUM_C) || !defined(MBEDTLS_SHA256_C) || !defined(MBEDTLS_SHA512_C)
#error "OTA verification needs MBEDTLS_BIGNUM_C, MBEDTLS_SHA256_C and MBEDTLS_SHA512_C"
#endif

#define SYNAPSE_OTA_HEADER_LEN 28U
#define SYNAPSE_OTA_SIGNATURE_LEN 64U
#define SYNAPSE_OTA_POINT_LEN 32U
#define SYNAPSE_OTA_BUNDLE_OVERHEAD (SYNAPSE_OTA_HEADER_LEN + SYNAPSE_OTA_SIGNATURE_LEN)
#define OTA_BOOT_MAGIC 0x534E4F54U /* "SNOT" */

static const char *TAG = "SYNAPSE_OTA";
static const uint8_t s_magic[8] = {'S', 'Y', 'N', 'O', 'T', 'A', '0', '1'};
/* The terminating NUL is part of the signed domain separator. */
static const char s_domain[] = "SYNAPSE-24-OTA-v1";

/* RFC 8032 constants, big-endian for mbedtls_mpi_read_binary(). */
static const uint8_t k_prime[32] = {
    0x7f, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
    0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xed,
};
static const uint8_t k_order[32] = {
    0x10, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x14, 0xde, 0xf9, 0xde, 0xa2, 0xf7, 0x9c, 0xd6, 0x58, 0x12, 0x63, 0x1a, 0x5c, 0xf5, 0xd3, 0xed,
};
static const uint8_t k_curve_d[32] = {
    0x52, 0x03, 0x6c, 0xee, 0x2b, 0x6f, 0xfe, 0x73, 0x8c, 0xc7, 0x40, 0x79, 0x77, 0x79, 0xe8, 0x98,
    0x00, 0x70, 0x0a, 0x4d, 0x41, 0x41, 0xd8, 0xab, 0x75, 0xeb, 0x4d, 0xca, 0x13, 0x59, 0x78, 0xa3,
};
/* Compressed Edwards25519 base point (y even). */
static const uint8_t k_base_point[32] = {
    0x58, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66,
    0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66,
};

typedef struct {
    mbedtls_mpi x;
    mbedtls_mpi y;
    mbedtls_mpi z;
    mbedtls_mpi t;
} ed_point_t;

typedef struct {
    uint32_t magic;
    uint8_t boots;
} ota_boots_t;

/* RTC memory survives watchdog/software resets, unlike a plain static. */
static ota_boots_t s_boots RTC_NOINIT_ATTR;
static bool s_pending;
static bool s_warned;

#define OTA_CHECK(call) \
    do { \
        if ((call) != 0) { \
            goto cleanup; \
        } \
    } while (0)

static uint32_t read_le32(const uint8_t *raw) {
    return (uint32_t)raw[0] | ((uint32_t)raw[1] << 8) | ((uint32_t)raw[2] << 16) | ((uint32_t)raw[3] << 24);
}

/* RFC 8032 reduces the full SHA-512 digest (LE) modulo the group order. */
static int mpi_from_le(const uint8_t *raw, size_t len, mbedtls_mpi *out) {
    uint8_t big[64];
    if (len > sizeof(big)) {
        return -1;
    }
    for (size_t i = 0; i < len; i++) {
        big[len - 1U - i] = raw[i];
    }
    return mbedtls_mpi_read_binary(out, big, len);
}

static void point_init(ed_point_t *pt) {
    mbedtls_mpi_init(&pt->x);
    mbedtls_mpi_init(&pt->y);
    mbedtls_mpi_init(&pt->z);
    mbedtls_mpi_init(&pt->t);
}

static void point_free(ed_point_t *pt) {
    mbedtls_mpi_free(&pt->x);
    mbedtls_mpi_free(&pt->y);
    mbedtls_mpi_free(&pt->z);
    mbedtls_mpi_free(&pt->t);
}

static int point_copy(ed_point_t *dst, const ed_point_t *src) {
    int ret = mbedtls_mpi_copy(&dst->x, &src->x);
    if (ret == 0) {
        ret = mbedtls_mpi_copy(&dst->y, &src->y);
    }
    if (ret == 0) {
        ret = mbedtls_mpi_copy(&dst->z, &src->z);
    }
    if (ret == 0) {
        ret = mbedtls_mpi_copy(&dst->t, &src->t);
    }
    return ret;
}

static int point_identity(ed_point_t *pt) {
    int ret = mbedtls_mpi_lset(&pt->x, 0);
    if (ret == 0) {
        ret = mbedtls_mpi_lset(&pt->y, 1);
    }
    if (ret == 0) {
        ret = mbedtls_mpi_lset(&pt->z, 1);
    }
    if (ret == 0) {
        ret = mbedtls_mpi_lset(&pt->t, 0);
    }
    return ret;
}

static int mpi_add_mod(mbedtls_mpi *out, const mbedtls_mpi *a, const mbedtls_mpi *b, const mbedtls_mpi *p) {
    int ret = mbedtls_mpi_add_mpi(out, a, b);
    if (ret == 0 && mbedtls_mpi_cmp_mpi(out, p) >= 0) {
        ret = mbedtls_mpi_sub_mpi(out, out, p);
    }
    return ret;
}

static int mpi_sub_mod(mbedtls_mpi *out, const mbedtls_mpi *a, const mbedtls_mpi *b, const mbedtls_mpi *p) {
    int ret = mbedtls_mpi_sub_mpi(out, a, b);
    if (ret == 0 && mbedtls_mpi_cmp_int(out, 0) < 0) {
        ret = mbedtls_mpi_add_mpi(out, out, p);
    }
    return ret;
}

/* Extended Edwards coordinates; out may alias either input. */
static int point_add(ed_point_t *out, const ed_point_t *p1, const ed_point_t *p2, const mbedtls_mpi *p,
                     const mbedtls_mpi *d2) {
    int ret = -1;
    mbedtls_mpi a, b, c, d, e, f, g, h, tmp, two;
    mbedtls_mpi_init(&a);
    mbedtls_mpi_init(&b);
    mbedtls_mpi_init(&c);
    mbedtls_mpi_init(&d);
    mbedtls_mpi_init(&e);
    mbedtls_mpi_init(&f);
    mbedtls_mpi_init(&g);
    mbedtls_mpi_init(&h);
    mbedtls_mpi_init(&tmp);
    mbedtls_mpi_init(&two);

    OTA_CHECK(mbedtls_mpi_lset(&two, 2));
    OTA_CHECK(mbedtls_mpi_sub_mpi(&a, &p1->y, &p1->x));
    OTA_CHECK(mbedtls_mpi_sub_mpi(&tmp, &p2->y, &p2->x));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&a, &a, &tmp));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&a, &a, p));
    OTA_CHECK(mbedtls_mpi_add_mpi(&b, &p1->y, &p1->x));
    OTA_CHECK(mbedtls_mpi_add_mpi(&tmp, &p2->y, &p2->x));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&b, &b, &tmp));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&b, &b, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&c, &p1->t, &p2->t));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&c, &c, d2));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&c, &c, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&d, &p1->z, &p2->z));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&d, &d, &two));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&d, &d, p));
    OTA_CHECK(mpi_sub_mod(&e, &b, &a, p));
    OTA_CHECK(mpi_sub_mod(&f, &d, &c, p));
    OTA_CHECK(mpi_add_mod(&g, &d, &c, p));
    OTA_CHECK(mpi_add_mod(&h, &b, &a, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&out->x, &e, &f));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&out->x, &out->x, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&out->y, &g, &h));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&out->y, &out->y, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&out->t, &e, &h));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&out->t, &out->t, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&out->z, &f, &g));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&out->z, &out->z, p));
    ret = 0;

cleanup:
    mbedtls_mpi_free(&a);
    mbedtls_mpi_free(&b);
    mbedtls_mpi_free(&c);
    mbedtls_mpi_free(&d);
    mbedtls_mpi_free(&e);
    mbedtls_mpi_free(&f);
    mbedtls_mpi_free(&g);
    mbedtls_mpi_free(&h);
    mbedtls_mpi_free(&tmp);
    mbedtls_mpi_free(&two);
    return ret;
}

static int point_mul(ed_point_t *out, const ed_point_t *base, const mbedtls_mpi *scalar, const mbedtls_mpi *p,
                     const mbedtls_mpi *d2) {
    int ret = -1;
    ed_point_t acc, q;
    point_init(&acc);
    point_init(&q);

    OTA_CHECK(point_identity(&acc));
    OTA_CHECK(point_copy(&q, base));
    for (unsigned int bit = 0; bit < 256U; bit++) {
        if (mbedtls_mpi_get_bit(scalar, bit) != 0) {
            OTA_CHECK(point_add(&acc, &acc, &q, p, d2));
        }
        if (bit < 255U) {
            OTA_CHECK(point_add(&q, &q, &q, p, d2));
        }
    }
    OTA_CHECK(point_copy(out, &acc));
    ret = 0;

cleanup:
    point_free(&acc);
    point_free(&q);
    return ret;
}

/* Decompress a 32-byte Edwards point, rejecting non-canonical encodings. */
static int point_decode(ed_point_t *out, const uint8_t raw[32], const mbedtls_mpi *p, const mbedtls_mpi *d,
                        const mbedtls_mpi *sqrt_m1, const mbedtls_mpi *exp_root) {
    int ret = -1;
    int sign = raw[31] >> 7;
    uint8_t le[32];
    mbedtls_mpi y, y2, u, v, inv, square, x, check, one;

    memcpy(le, raw, sizeof(le));
    le[31] &= 0x7fU;
    mbedtls_mpi_init(&y);
    mbedtls_mpi_init(&y2);
    mbedtls_mpi_init(&u);
    mbedtls_mpi_init(&v);
    mbedtls_mpi_init(&inv);
    mbedtls_mpi_init(&square);
    mbedtls_mpi_init(&x);
    mbedtls_mpi_init(&check);
    mbedtls_mpi_init(&one);

    OTA_CHECK(mpi_from_le(le, 32U, &y));
    if (mbedtls_mpi_cmp_mpi(&y, p) >= 0) {
        goto cleanup;
    }
    OTA_CHECK(mbedtls_mpi_lset(&one, 1));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&y2, &y, &y));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&y2, &y2, p));
    OTA_CHECK(mpi_sub_mod(&u, &y2, &one, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&v, d, &y2));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&v, &v, p));
    OTA_CHECK(mpi_add_mod(&v, &v, &one, p));
    if (mbedtls_mpi_cmp_int(&v, 0) == 0) {
        goto cleanup;
    }
    OTA_CHECK(mbedtls_mpi_inv_mod(&inv, &v, p));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&square, &u, &inv));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&square, &square, p));
    OTA_CHECK(mbedtls_mpi_exp_mod(&x, &square, exp_root, p, NULL));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&check, &x, &x));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&check, &check, p));
    if (mbedtls_mpi_cmp_mpi(&check, &square) != 0) {
        OTA_CHECK(mbedtls_mpi_mul_mpi(&x, &x, sqrt_m1));
        OTA_CHECK(mbedtls_mpi_mod_mpi(&x, &x, p));
        OTA_CHECK(mbedtls_mpi_mul_mpi(&check, &x, &x));
        OTA_CHECK(mbedtls_mpi_mod_mpi(&check, &check, p));
        if (mbedtls_mpi_cmp_mpi(&check, &square) != 0) {
            goto cleanup;
        }
    }
    /* RFC 8032 encodes the sign bit in x's parity; keep the even root first. */
    if (mbedtls_mpi_get_bit(&x, 0) != 0) {
        OTA_CHECK(mbedtls_mpi_sub_mpi(&x, p, &x));
    }
    if (sign != 0) {
        if (mbedtls_mpi_cmp_int(&x, 0) == 0) {
            goto cleanup;
        }
        OTA_CHECK(mbedtls_mpi_sub_mpi(&x, p, &x));
    }
    OTA_CHECK(mbedtls_mpi_lset(&out->z, 1));
    OTA_CHECK(mbedtls_mpi_copy(&out->y, &y));
    OTA_CHECK(mbedtls_mpi_copy(&out->x, &x));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&out->t, &x, &y));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&out->t, &out->t, p));
    ret = 0;

cleanup:
    mbedtls_mpi_free(&y);
    mbedtls_mpi_free(&y2);
    mbedtls_mpi_free(&u);
    mbedtls_mpi_free(&v);
    mbedtls_mpi_free(&inv);
    mbedtls_mpi_free(&square);
    mbedtls_mpi_free(&x);
    mbedtls_mpi_free(&check);
    mbedtls_mpi_free(&one);
    return ret;
}

static int point_equal(const ed_point_t *a, const ed_point_t *b, const mbedtls_mpi *p) {
    int ret = 0;
    mbedtls_mpi left, right;
    mbedtls_mpi_init(&left);
    mbedtls_mpi_init(&right);

    /* Projective equality: x1*z2 == x2*z1 and y1*z2 == y2*z1 (mod p). */
    if (mbedtls_mpi_mul_mpi(&left, &a->x, &b->z) != 0 ||
        mbedtls_mpi_mod_mpi(&left, &left, p) != 0 ||
        mbedtls_mpi_mul_mpi(&right, &b->x, &a->z) != 0 ||
        mbedtls_mpi_mod_mpi(&right, &right, p) != 0 ||
        mbedtls_mpi_cmp_mpi(&left, &right) != 0) {
        goto cleanup;
    }
    if (mbedtls_mpi_mul_mpi(&left, &a->y, &b->z) != 0 ||
        mbedtls_mpi_mod_mpi(&left, &left, p) != 0 ||
        mbedtls_mpi_mul_mpi(&right, &b->y, &a->z) != 0 ||
        mbedtls_mpi_mod_mpi(&right, &right, p) != 0 ||
        mbedtls_mpi_cmp_mpi(&left, &right) != 0) {
        goto cleanup;
    }
    ret = 1;

cleanup:
    mbedtls_mpi_free(&left);
    mbedtls_mpi_free(&right);
    return ret;
}

/* RFC 8032 verification of a 64-byte signature against a pinned public key. */
static int ed25519_verify_digest(const uint8_t digest[64], const uint8_t sig[64], const uint8_t pub[32]) {
    int ret = -1;
    mbedtls_mpi p, order, d, d2, sqrt_m1, two, exp_root, exp_sqrt, s, h;
    ed_point_t r_pt, a_pt, base, s_b, r_plus_ha, h_a;

    mbedtls_mpi_init(&p);
    mbedtls_mpi_init(&order);
    mbedtls_mpi_init(&d);
    mbedtls_mpi_init(&d2);
    mbedtls_mpi_init(&sqrt_m1);
    mbedtls_mpi_init(&two);
    mbedtls_mpi_init(&exp_root);
    mbedtls_mpi_init(&exp_sqrt);
    mbedtls_mpi_init(&s);
    mbedtls_mpi_init(&h);
    point_init(&r_pt);
    point_init(&a_pt);
    point_init(&base);
    point_init(&s_b);
    point_init(&r_plus_ha);
    point_init(&h_a);

    OTA_CHECK(mbedtls_mpi_read_binary(&p, k_prime, sizeof(k_prime)));
    OTA_CHECK(mbedtls_mpi_read_binary(&order, k_order, sizeof(k_order)));
    OTA_CHECK(mbedtls_mpi_read_binary(&d, k_curve_d, sizeof(k_curve_d)));
    OTA_CHECK(mbedtls_mpi_lset(&two, 2));
    OTA_CHECK(mbedtls_mpi_mul_mpi(&d2, &d, &two));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&d2, &d2, &p));
    /* sqrt exponent (p-1)/4 and the x-recovery exponent (p+3)/8. */
    OTA_CHECK(mbedtls_mpi_copy(&exp_sqrt, &p));
    OTA_CHECK(mbedtls_mpi_sub_int(&exp_sqrt, &exp_sqrt, 1));
    OTA_CHECK(mbedtls_mpi_shift_r(&exp_sqrt, 2));
    OTA_CHECK(mbedtls_mpi_exp_mod(&sqrt_m1, &two, &exp_sqrt, &p, NULL));
    OTA_CHECK(mbedtls_mpi_copy(&exp_root, &p));
    OTA_CHECK(mbedtls_mpi_add_int(&exp_root, &exp_root, 3));
    OTA_CHECK(mbedtls_mpi_shift_r(&exp_root, 3));

    OTA_CHECK(point_decode(&r_pt, sig, &p, &d, &sqrt_m1, &exp_root));
    OTA_CHECK(point_decode(&a_pt, pub, &p, &d, &sqrt_m1, &exp_root));
    OTA_CHECK(point_decode(&base, k_base_point, &p, &d, &sqrt_m1, &exp_root));
    OTA_CHECK(mpi_from_le(sig + 32U, 32U, &s));
    if (mbedtls_mpi_cmp_mpi(&s, &order) >= 0) {
        goto cleanup; /* Non-canonical S, never accept. */
    }
    OTA_CHECK(mpi_from_le(digest, 64U, &h));
    OTA_CHECK(mbedtls_mpi_mod_mpi(&h, &h, &order));
    OTA_CHECK(point_mul(&s_b, &base, &s, &p, &d2));
    OTA_CHECK(point_mul(&h_a, &a_pt, &h, &p, &d2));
    OTA_CHECK(point_add(&r_plus_ha, &r_pt, &h_a, &p, &d2));
    if (point_equal(&s_b, &r_plus_ha, &p) != 1) {
        goto cleanup;
    }
    ret = 0;

cleanup:
    mbedtls_mpi_free(&p);
    mbedtls_mpi_free(&order);
    mbedtls_mpi_free(&d);
    mbedtls_mpi_free(&d2);
    mbedtls_mpi_free(&sqrt_m1);
    mbedtls_mpi_free(&two);
    mbedtls_mpi_free(&exp_root);
    mbedtls_mpi_free(&exp_sqrt);
    mbedtls_mpi_free(&s);
    mbedtls_mpi_free(&h);
    point_free(&r_pt);
    point_free(&a_pt);
    point_free(&base);
    point_free(&s_b);
    point_free(&r_plus_ha);
    point_free(&h_a);
    return ret;
}

esp_err_t synapse_ota_verify_bundle(const uint8_t *bundle, size_t bundle_len, const uint8_t **image,
                                    size_t *image_len) {
    uint8_t key_hash[32];
    uint8_t digest[64];
    size_t expected_len;
    esp_err_t err = SYNAPSE_OTA_ERR_MALFORMED;
    mbedtls_sha512_context sha;

    if (bundle == NULL || image == NULL || image_len == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    if (bundle_len < SYNAPSE_OTA_BUNDLE_OVERHEAD) {
        ESP_LOGE(TAG, "Bundle too short: %u bytes", (unsigned)bundle_len);
        return err;
    }
    if ((size_t)read_le32(bundle + 16U) > SIZE_MAX - SYNAPSE_OTA_BUNDLE_OVERHEAD) {
        ESP_LOGE(TAG, "Declared image length overflows");
        return err;
    }
    expected_len = (size_t)read_le32(bundle + 16U) + SYNAPSE_OTA_BUNDLE_OVERHEAD;
    if (memcmp(bundle, s_magic, sizeof(s_magic)) != 0 || bundle[8] != 1U || bundle[9] != 1U ||
        bundle[10] != 0U || bundle[11] != 0U || bundle[12] != 0U || bundle[13] != 0U || bundle[14] != 0U ||
        bundle[15] != 0U || bundle_len != expected_len) {
        ESP_LOGE(TAG, "Malformed OTA bundle (version/algorithm/reserved/length)");
        return err;
    }

    /* The public half is pinned by the generated header; no private key here. */
    if (mbedtls_sha256(SYNAPSE_OTA_PUBKEY_RAW, SYNAPSE_OTA_PUBKEY_LEN, key_hash, 0) != 0) {
        return ESP_FAIL;
    }
    if (memcmp(key_hash, SYNAPSE_OTA_PUBKEY_HASH, SYNAPSE_OTA_PUBKEY_HASH_LEN) != 0 ||
        memcmp(key_hash, bundle + 20U, 8U) != 0) {
        ESP_LOGE(TAG, "Bundle key id does not match the pinned public key");
        return SYNAPSE_OTA_ERR_KEY_MISMATCH;
    }

    mbedtls_sha512_init(&sha);
    /* RFC 8032 hashes R || A || message; the domain prefix starts message. */
    if (mbedtls_sha512_starts(&sha, 0) != 0 ||
        mbedtls_sha512_update(&sha, bundle + SYNAPSE_OTA_HEADER_LEN, SYNAPSE_OTA_POINT_LEN) != 0 ||
        mbedtls_sha512_update(&sha, SYNAPSE_OTA_PUBKEY_RAW, SYNAPSE_OTA_PUBKEY_LEN) != 0 ||
        mbedtls_sha512_update(&sha, (const unsigned char *)s_domain, sizeof(s_domain)) != 0 ||
        mbedtls_sha512_update(&sha, bundle, SYNAPSE_OTA_HEADER_LEN) != 0 ||
        mbedtls_sha512_update(&sha, bundle + SYNAPSE_OTA_BUNDLE_OVERHEAD,
                              bundle_len - SYNAPSE_OTA_BUNDLE_OVERHEAD) != 0 ||
        mbedtls_sha512_finish(&sha, digest) != 0) {
        ESP_LOGE(TAG, "Could not hash the OTA bundle");
        mbedtls_sha512_free(&sha);
        return ESP_FAIL;
    }
    mbedtls_sha512_free(&sha);

    if (ed25519_verify_digest(digest, bundle + SYNAPSE_OTA_HEADER_LEN, SYNAPSE_OTA_PUBKEY_RAW) != 0) {
        ESP_LOGE(TAG, "Ed25519 signature verification FAILED - image rejected");
        return SYNAPSE_OTA_ERR_SIGNATURE;
    }
    *image = bundle + SYNAPSE_OTA_BUNDLE_OVERHEAD;
    *image_len = bundle_len - SYNAPSE_OTA_BUNDLE_OVERHEAD;
    err = ESP_OK;
    return err;
}

esp_err_t synapse_ota_init(void) {
    const esp_partition_t *running = esp_ota_get_running_partition();
    esp_ota_img_states_t state;
    esp_err_t err;

    if (running == NULL) {
        ESP_LOGE(TAG, "No running partition");
        return ESP_ERR_NOT_FOUND;
    }
    err = esp_ota_get_state_partition(running, &state);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Could not read app state: %s", esp_err_to_name(err));
        return err;
    }
    if (s_boots.magic != OTA_BOOT_MAGIC) {
        s_boots.magic = OTA_BOOT_MAGIC;
        s_boots.boots = 0;
    }
    s_pending = (state == ESP_OTA_IMG_PENDING_VERIFY);
    s_warned = false;
    if (!s_pending) {
        s_boots.boots = 0;
        ESP_LOGI(TAG, "OTA init: running app is confirmed");
        return ESP_OK;
    }

    if (s_boots.boots < SYNAPSE_OTA_MAX_FAILED_BOOTS) {
        s_boots.boots++;
    }
    ESP_LOGW(TAG, "Pending verify: boot %u/%u; call synapse_ota_confirm() after the health check",
             (unsigned)s_boots.boots, (unsigned)SYNAPSE_OTA_MAX_FAILED_BOOTS);
    if (s_boots.boots >= SYNAPSE_OTA_MAX_FAILED_BOOTS) {
        ESP_LOGE(TAG, "Three unconfirmed boots: rolling back to the previous app");
        err = esp_ota_mark_app_invalid_rollback_and_reboot();
        if (err != ESP_OK) {
            /* Keep the counter at three so the next boot retries the rollback. */
            ESP_LOGE(TAG, "Rollback failed: %s", esp_err_to_name(err));
        } else {
            s_boots.boots = 0;
        }
        return err;
    }
    return ESP_OK;
}

esp_err_t synapse_ota_confirm(void) {
    esp_err_t err;

    if (!s_pending) {
        return ESP_OK; /* Idempotent: no image to confirm. */
    }
    err = esp_ota_mark_app_valid_cancel_rollback();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Could not confirm app: %s", esp_err_to_name(err));
        return err;
    }
    s_pending = false;
    s_boots.boots = 0;
    ESP_LOGI(TAG, "Running app confirmed; rollback cancelled");
    return ESP_OK;
}

bool synapse_ota_is_pending_verify(void) {
    return s_pending;
}

uint8_t synapse_ota_boot_attempts(void) {
    return s_boots.boots;
}

void synapse_ota_process(void) {
    /* No transfer protocol in this slice: see the module docstring. */
    if (s_pending && !s_warned) {
        ESP_LOGW(TAG, "App is still pending verification; health check must call synapse_ota_confirm()");
        s_warned = true;
    }
}
