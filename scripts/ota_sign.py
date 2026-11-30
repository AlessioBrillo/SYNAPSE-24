#!/usr/bin/env python3
"""Sign, verify and pin Ed25519 keys for the SYNAPSE-24 band OTA chain.

Scope: this tool and ``firmware/esp32_band/ota`` implement the *verification and
rollback* chain only (PDR-01). There is no remote/ BLE transfer protocol here:
that is a later, separately gated step after G1 and after PDR-02/PDR-06 are
decided. Nothing in this file writes to a device or enables ``FEATURE_OTA`` in a
product image.

The Ed25519 implementation below is a small, explicit RFC 8032 pure-Python
signer/verifier. It avoids an external crypto dependency so the host gate works
on machines where native crypto DLLs are blocked by Application Control. It is
not a general-purpose crypto library: it only handles 32-byte seeds, 32-byte
public keys and 64-byte signatures. Keys are PEM (PKCS#8 / SPKI, the format
``openssl genpkey -algorithm ED25519`` writes). Private keys are NEVER embedded
in firmware; ``emit-header`` publishes only the public half and its SHA-256.

Bundle v1 layout (all integers little-endian)::

    offset  size  field
    0       8     magic "SYNOTA01"
    8       1     format version (1)
    9       1     signature algorithm (1 = Ed25519)
    10      6     reserved, zero
    16      4     image length
    20      8     key id = SHA-256(public key)[:8]
    28      64    Ed25519 signature over DOMAIN + bytes[0:28] + image
    92      N     image bytes (exactly N = image length; no trailing data)

The same domain-separated message is built by the C verifier. Changing any
byte of the header or the image invalidates the signature.

    uv run python scripts/ota_sign.py keygen tests/fixtures/ota_test_key.pem
    uv run python scripts/ota_sign.py sign fw.bin key.pem fw.signed
    uv run python scripts/ota_sign.py verify fw.signed --public-key pub.pem
    uv run python scripts/ota_sign.py emit-header pub.pem \
        firmware/esp32_band/ota/synapse_ota_pubkey.h
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_MINUS_ONE = pow(2, (P - 1) // 4, P)

MAGIC = b"SYNOTA01"
VERSION = 1
ALGORITHM_ED25519 = 1
HEADER_LEN = 28
SIGNATURE_LEN = 64
DOMAIN = b"SYNAPSE-24-OTA-v1\x00"

_PRIVATE_DER_PREFIX = bytes.fromhex("302e020100300506032b657004220420")
_PUBLIC_DER_PREFIX = bytes.fromhex("302a300506032b6570032100")

Point = tuple[int, int, int, int]
_IDENTITY: Point = (0, 1, 1, 0)


def _int_from_le(raw: bytes) -> int:
    """Decode a little-endian scalar."""
    return int.from_bytes(raw, "little")


def _sqrt_maybe(value: int) -> int | None:
    """Return a square root modulo P, or None when ``value`` is not a square."""
    root = pow(value, (P + 3) // 8, P)
    if (root * root - value) % P == 0:
        return root
    root = (root * SQRT_MINUS_ONE) % P
    if (root * root - value) % P == 0:
        return root
    return None


def _xrecover(square: int) -> int:
    """Recover the even x for a given x^2 on Edwards25519."""
    root = _sqrt_maybe(square)
    if root is None:
        msg = "y coordinate is not on the Ed25519 curve"
        raise ValueError(msg)
    return root if root % 2 == 0 else P - root


_BY = (4 * pow(5, P - 2, P)) % P
_BASE: Point = (
    _xrecover(((_BY * _BY - 1) * pow(D * _BY * _BY + 1, P - 2, P)) % P),
    _BY,
    1,
    0,
)
_BASE = (_BASE[0], _BASE[1], 1, (_BASE[0] * _BASE[1]) % P)


def _add(p1: Point, p2: Point) -> Point:
    """Add two points in extended Edwards coordinates (RFC 8032 formulas)."""
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = 2 * D * t1 * t2 % P
    d = 2 * z1 * z2 % P
    e, f = (b - a) % P, (d - c) % P
    g, h = (d + c) % P, (b + a) % P
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(point: Point, scalar: int) -> Point:
    """Multiply a point by a scalar (simple LSB-first double-and-add)."""
    result = _IDENTITY
    addend = point
    while scalar:
        if scalar & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        scalar >>= 1
    return result


def _encode(point: Point) -> bytes:
    """Encode a point in the 32-byte compressed Edwards form."""
    x, y, z, _ = point
    inv_z = pow(z, P - 2, P)
    x, y = x * inv_z % P, y * inv_z % P
    raw = bytearray(y.to_bytes(32, "little"))
    raw[31] |= (x & 1) << 7
    return bytes(raw)


def _decode(raw: bytes) -> Point:
    """Decode a compressed point, rejecting non-canonical/non-curve values."""
    if len(raw) != 32:
        msg = "point must be 32 bytes"
        raise ValueError(msg)
    sign = raw[31] >> 7
    y = _int_from_le(raw) & ((1 << 255) - 1)
    if y >= P:
        msg = "non-canonical point"
        raise ValueError(msg)
    denominator = pow(D * y * y + 1, P - 2, P)
    if denominator == 0:
        msg = "point has no valid x"
        raise ValueError(msg)
    square = (y * y - 1) * denominator % P
    x = _xrecover(square)
    if (x & 1) != sign:
        x = P - x
    if (x * x - square) % P != 0:
        msg = "point is not on the Ed25519 curve"
        raise ValueError(msg)
    if sign and x == 0:
        msg = "non-canonical negative zero point"
        raise ValueError(msg)
    return (x, y, 1, x * y % P)


def _clamp(seed: bytes) -> int:
    """Derive the clamped scalar from the 32-byte secret seed."""
    if len(seed) != 32:
        msg = "Ed25519 seed must be 32 bytes"
        raise ValueError(msg)
    digest = bytearray(hashlib.sha512(seed).digest()[:32])
    digest[0] &= 248
    digest[31] &= 127
    digest[31] |= 64
    return _int_from_le(bytes(digest))


def public_from_seed(seed: bytes) -> bytes:
    """Derive the 32-byte public key from a PKCS#8 Ed25519 seed."""
    return _encode(_mul(_BASE, _clamp(seed)))


def sign(message: bytes, seed: bytes) -> bytes:
    """Return the 64-byte RFC 8032 signature of ``message`` with ``seed``."""
    digest = hashlib.sha512(seed).digest()
    prefix, scalar_bytes = digest[32:], bytearray(digest[:32])
    scalar_bytes[0] &= 248
    scalar_bytes[31] &= 127
    scalar_bytes[31] |= 64
    a = _int_from_le(bytes(scalar_bytes))
    r = _int_from_le(hashlib.sha512(prefix + message).digest()) % L
    encoded_r = _encode(_mul(_BASE, r))
    k = _int_from_le(hashlib.sha512(encoded_r + public_from_seed(seed) + message).digest()) % L
    return encoded_r + ((r + k * a) % L).to_bytes(32, "little")


def ed25519_verify(message: bytes, signature: bytes, public: bytes) -> bool:
    """Verify an RFC 8032 signature; malformed inputs are simply invalid."""
    if len(signature) != SIGNATURE_LEN or len(public) != 32:
        return False
    try:
        encoded_r = signature[:32]
        r_point = _decode(encoded_r)
        a_point = _decode(public)
    except ValueError:
        return False
    scalar_s = _int_from_le(signature[32:])
    if scalar_s >= L:
        return False
    scalar_h = _int_from_le(hashlib.sha512(encoded_r + public + message).digest()) % L
    left = _encode(_mul(_BASE, scalar_s))
    # Ed25519 checks [S]B == R + [h]A.
    right = _encode(_add(r_point, _mul(a_point, scalar_h)))
    return secrets.compare_digest(left, right)


def _pem(label: str, der: bytes) -> str:
    """Wrap DER bytes in a PEM envelope."""
    body = base64.b64encode(der).decode("ascii")
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def generate_private_pem() -> str:
    """Generate a fresh test-only Ed25519 private key in PKCS#8 PEM."""
    return _pem("PRIVATE KEY", _PRIVATE_DER_PREFIX + secrets.token_bytes(32))


def _decode_pem(path: Path, label: str, prefix: bytes) -> bytes:
    """Read one Ed25519 PEM key and return its 32 raw bytes."""
    lines = path.read_text(encoding="ascii").splitlines()
    if not lines or lines[0] != f"-----BEGIN {label}-----" or lines[-1] != f"-----END {label}-----":
        msg = f"{path}: expected a PEM {label}"
        raise ValueError(msg)
    der = base64.b64decode("".join(lines[1:-1]), validate=True)
    if not der.startswith(prefix) or len(der) != len(prefix) + 32:
        msg = f"{path}: not an Ed25519 {label.lower()}"
        raise ValueError(msg)
    return der[len(prefix) :]


def load_seed(path: Path) -> bytes:
    """Load a PKCS#8 PEM Ed25519 private seed."""
    return _decode_pem(path, "PRIVATE KEY", _PRIVATE_DER_PREFIX)


def load_public_key(path: Path) -> bytes:
    """Load a public key from SPKI PEM; a private PEM is also accepted."""
    text = path.read_text(encoding="ascii")
    if "-----BEGIN PRIVATE KEY-----" in text:
        return public_from_seed(load_seed(path))
    return _decode_pem(path, "PUBLIC KEY", _PUBLIC_DER_PREFIX)


def build_bundle(image: bytes, seed: bytes) -> bytes:
    """Build a signed v1 bundle around a raw firmware image."""
    public = public_from_seed(seed)
    key_id = hashlib.sha256(public).digest()[:8]
    header = (
        MAGIC
        + bytes((VERSION, ALGORITHM_ED25519, 0, 0, 0, 0, 0, 0))
        + len(image).to_bytes(4, "little")
        + key_id
    )
    signature = sign(DOMAIN + header + image, seed)
    return header + signature + image


def verify_bundle(bundle: bytes, public: bytes) -> bytes:
    """Verify a bundle, returning the raw image or raising ``ValueError``."""
    overhead = HEADER_LEN + SIGNATURE_LEN
    if len(bundle) < overhead:
        msg = "bundle is shorter than its header and signature"
        raise ValueError(msg)
    header, signature, image = (
        bundle[:HEADER_LEN],
        bundle[HEADER_LEN:overhead],
        bundle[overhead:],
    )
    if header[:8] != MAGIC:
        msg = "bad OTA bundle magic"
        raise ValueError(msg)
    if header[8] != VERSION:
        msg = f"unsupported OTA bundle version: {header[8]}"
        raise ValueError(msg)
    if header[9] != ALGORITHM_ED25519:
        msg = f"unsupported OTA signature algorithm: {header[9]}"
        raise ValueError(msg)
    if any(header[10:16]):
        msg = "reserved OTA header bytes are not zero"
        raise ValueError(msg)
    image_len = _int_from_le(header[16:20])
    if image_len != len(image):
        msg = "bundle image length does not match its header"
        raise ValueError(msg)
    if header[20:28] != hashlib.sha256(public).digest()[:8]:
        msg = "bundle key id does not match the pinned public key"
        raise ValueError(msg)
    if not ed25519_verify(DOMAIN + header + image, signature, public):
        msg = "invalid OTA signature"
        raise ValueError(msg)
    return image


def _c_array(name: str, data: bytes) -> str:
    """Format bytes as a C uint8_t array literal."""
    lines = [
        "    " + ", ".join(f"0x{byte:02x}" for byte in data[i : i + 8]) + ","
        for i in range(0, len(data), 8)
    ]
    return f"static const uint8_t {name}[] = {{\n" + "\n".join(lines) + "\n};"


def emit_header(public: bytes) -> str:
    """Render the generated C header that pins a public key and its hash."""
    digest = hashlib.sha256(public).digest()
    return (
        "/**\n"
        " * @file synapse_ota_pubkey.h\n"
        " * @brief GENERATED by scripts/ota_sign.py emit-header -- do not edit.\n"
        " * Public key only: the private signing key is NEVER embedded in firmware.\n"
        " * Replace this header at release with the release key's public half.\n"
        " */\n"
        "#ifndef SYNAPSE_OTA_PUBKEY_H\n"
        "#define SYNAPSE_OTA_PUBKEY_H\n\n"
        "#include <stdint.h>\n\n"
        "#define SYNAPSE_OTA_PUBKEY_LEN 32U\n"
        "#define SYNAPSE_OTA_PUBKEY_HASH_LEN 32U\n\n"
        f"{_c_array('SYNAPSE_OTA_PUBKEY_RAW', public)}\n\n"
        f"{_c_array('SYNAPSE_OTA_PUBKEY_HASH', digest)}\n\n"
        f'#define SYNAPSE_OTA_PUBKEY_HASH_HEX "{digest.hex()}"\n'
        f'#define SYNAPSE_OTA_KEY_ID_HEX "{digest[:8].hex()}"\n\n'
        "#endif /* SYNAPSE_OTA_PUBKEY_H */\n"
    )


def _cmd_keygen(args: argparse.Namespace) -> int:
    output: Path = args.output
    output.write_text(generate_private_pem(), encoding="ascii")
    try:
        output.chmod(0o600)
    except OSError:
        pass  # Windows and bind mounts need not support POSIX modes.
    print(f"Wrote test-only Ed25519 private key: {output}")
    return 0


def _cmd_sign(args: argparse.Namespace) -> int:
    image: bytes = args.input.read_bytes()
    bundle = build_bundle(image, load_seed(args.private_key))
    args.output.write_bytes(bundle)
    print(f"Signed {len(image)} bytes -> {args.output} ({len(bundle)} bytes)")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    public = load_public_key(args.public_key)
    try:
        image = verify_bundle(args.bundle.read_bytes(), public)
    except ValueError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"OK: valid signature, {len(image)} image bytes")
    return 0


def _cmd_emit_header(args: argparse.Namespace) -> int:
    args.output.write_text(emit_header(load_public_key(args.public_key)), encoding="ascii")
    print(f"Wrote public-key pin header: {args.output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser (kept separate so tests can exercise it directly)."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    keygen = commands.add_parser("keygen", help="generate a test-only Ed25519 PEM key")
    keygen.add_argument("output", type=Path)
    keygen.set_defaults(handler=_cmd_keygen)

    sign = commands.add_parser("sign", help="sign a raw firmware image")
    sign.add_argument("input", type=Path)
    sign.add_argument("private_key", type=Path)
    sign.add_argument("output", type=Path)
    sign.set_defaults(handler=_cmd_sign)

    verify = commands.add_parser("verify", help="verify a signed bundle")
    verify.add_argument("bundle", type=Path)
    verify.add_argument(
        "--public-key",
        type=Path,
        required=True,
        help="PEM public key (or private key) to pin; CI may pass a non-test key",
    )
    verify.set_defaults(handler=_cmd_verify)

    emit = commands.add_parser("emit-header", help="pin a public key hash in a C header")
    emit.add_argument("output", type=Path)
    emit.add_argument("--public-key", type=Path, required=True)
    emit.set_defaults(handler=_cmd_emit_header)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns a process exit code."""
    args = build_parser().parse_args(argv)
    handler = cast(Callable[[argparse.Namespace], int], args.handler)
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
