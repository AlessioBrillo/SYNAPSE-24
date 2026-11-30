"""Signed OTA bundles must verify, fail on tampering and pin the right key."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
TEST_KEY = FIXTURES / "ota_test_key.pem"
PROD_LIKE_KEY = FIXTURES / "ota_prod_like_key.pem"
SCRIPT = ROOT / "scripts" / "ota_sign.py"
PUBKEY_HEADER = ROOT / "firmware" / "esp32_band" / "ota" / "synapse_ota_pubkey.h"

sys.path.insert(0, str(ROOT))

from scripts import ota_sign as ota  # noqa: E402


def run_cli(*args: str | Path) -> subprocess.CompletedProcess[str]:
    """Run the signing CLI with the project interpreter."""
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), *(str(arg) for arg in args)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_rfc8032_vector_matches_the_reference() -> None:
    """The dependency-free verifier must agree with the published vector."""
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    signature = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e0652249015"
        "55fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    assert ota.public_from_seed(seed) == public
    assert ota.sign(b"", seed) == signature
    assert ota.ed25519_verify(b"", signature, public)
    assert not ota.ed25519_verify(b"tampered", signature, public)


def test_a_valid_signed_bundle_verifies(tmp_path: Path) -> None:
    image = b"\xea\x02\x00\x00SYNAPSE firmware image" * 7
    bundle = ota.build_bundle(image, ota.load_seed(TEST_KEY))
    signed = tmp_path / "fw.signed"
    signed.write_bytes(bundle)

    assert ota.verify_bundle(bundle, ota.load_public_key(TEST_KEY)) == image
    result = run_cli("verify", signed, "--public-key", TEST_KEY)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK: valid signature" in result.stdout


def test_tampered_image_fails_verification(tmp_path: Path) -> None:
    bundle = bytearray(ota.build_bundle(b"valid firmware image", ota.load_seed(TEST_KEY)))
    bundle[-1] ^= 0x01
    signed = tmp_path / "tampered.signed"
    signed.write_bytes(bytes(bundle))

    with pytest.raises(ValueError, match="invalid OTA signature"):
        ota.verify_bundle(bytes(bundle), ota.load_public_key(TEST_KEY))
    result = run_cli("verify", signed, "--public-key", TEST_KEY)
    assert result.returncode != 0
    assert "invalid OTA signature" in result.stdout


def test_wrong_key_fails_verification(tmp_path: Path) -> None:
    bundle = ota.build_bundle(b"firmware signed by the test key", ota.load_seed(TEST_KEY))
    signed = tmp_path / "wrong-key.signed"
    signed.write_bytes(bundle)

    with pytest.raises(ValueError, match="key id"):
        ota.verify_bundle(bundle, ota.load_public_key(PROD_LIKE_KEY))
    result = run_cli("verify", signed, "--public-key", PROD_LIKE_KEY)
    assert result.returncode != 0
    assert "does not match the pinned public key" in result.stdout


def test_header_length_and_magic_tampering_are_rejected() -> None:
    bundle = ota.build_bundle(b"firmware", ota.load_seed(TEST_KEY))
    public = ota.load_public_key(TEST_KEY)
    with pytest.raises(ValueError, match="image length"):
        ota.verify_bundle(bundle[:-1], public)

    bad_magic = bytearray(bundle)
    bad_magic[0] = ord("X")
    with pytest.raises(ValueError, match="magic"):
        ota.verify_bundle(bytes(bad_magic), public)


def test_emit_header_pins_the_sha256_of_the_requested_key(tmp_path: Path) -> None:
    public = ota.load_public_key(PROD_LIKE_KEY)
    header = ota.emit_header(public)
    digest = hashlib.sha256(public).hexdigest()
    assert f'#define SYNAPSE_OTA_PUBKEY_HASH_HEX "{digest}"' in header
    assert f'#define SYNAPSE_OTA_KEY_ID_HEX "{digest[:16]}"' in header
    assert "PRIVATE KEY" not in header

    output = tmp_path / "pubkey.h"
    result = run_cli("emit-header", "--public-key", PROD_LIKE_KEY, output)
    assert result.returncode == 0, result.stdout + result.stderr
    assert output.read_text(encoding="ascii") == header
    assert f'"{digest}"' in PUBKEY_HEADER.read_text(encoding="ascii")


def test_keygen_cli_produces_a_usable_test_key(tmp_path: Path) -> None:
    key = tmp_path / "fresh_key.pem"
    result = run_cli("keygen", key)
    assert result.returncode == 0, result.stdout + result.stderr

    image = b"freshly signed firmware"
    bundle = ota.build_bundle(image, ota.load_seed(key))
    assert ota.verify_bundle(bundle, ota.load_public_key(key)) == image


def test_sign_cli_writes_a_bundle_the_verify_cli_accepts(tmp_path: Path) -> None:
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\x00\x01\x02application image")
    bundle = tmp_path / "fw.signed"
    signed = run_cli("sign", image, TEST_KEY, bundle)
    assert signed.returncode == 0, signed.stdout + signed.stderr
    assert bundle.read_bytes() == ota.build_bundle(image.read_bytes(), ota.load_seed(TEST_KEY))

    verified = run_cli("verify", bundle, "--public-key", TEST_KEY)
    assert verified.returncode == 0, verified.stdout + verified.stderr
