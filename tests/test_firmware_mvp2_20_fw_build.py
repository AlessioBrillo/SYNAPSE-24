"""MVP-2.20: the status frame names the image that is running (``app_main`` builds only under ESP-IDF)."""

from __future__ import annotations

from pathlib import Path

MAIN = Path(__file__).resolve().parents[1] / "firmware" / "esp32_band" / "main"


def test_fw_build_is_the_head_of_the_elf_sha256_big_endian() -> None:
    code = (MAIN / "app_main.c").read_text(encoding="utf-8")
    assert "esp_app_get_description()->app_elf_sha256" in code
    for index, shift in ((0, "<< 24"), (1, "<< 16"), (2, "<< 8")):
        assert f"(uint32_t)sha[{index}] {shift}" in code
    assert "st->fw_build = 0" not in code
    assert "esp_app_format" in (MAIN / "CMakeLists.txt").read_text(encoding="utf-8")
