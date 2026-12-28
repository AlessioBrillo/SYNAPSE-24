# SPDX-FileCopyrightText: 2026 SYNAPSE-24 contributors
# SPDX-License-Identifier: Apache-2.0

"""The band answers only over an encrypted link (contract 2.6), so the PC pairs first."""

from __future__ import annotations

import asyncio
import logging

import pytest

from synapse_device.transport import pair_link


class _Client:
    def __init__(self, answer: bool | type[Exception]) -> None:
        self.answer = answer
        self.calls = 0

    async def pair(self) -> bool:
        self.calls += 1
        if isinstance(self.answer, bool):
            return self.answer
        raise self.answer


def test_a_paired_client_goes_on_in_silence(caplog: pytest.LogCaptureFixture) -> None:
    client = _Client(True)
    asyncio.run(pair_link(client))
    assert client.calls == 1
    assert not caplog.records


def test_a_refused_pairing_says_what_to_do(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        asyncio.run(pair_link(_Client(False)))
    assert "BOOT" in caplog.text


def test_macos_pairs_by_itself() -> None:
    asyncio.run(pair_link(_Client(NotImplementedError)))


def test_a_real_pairing_error_is_not_hidden() -> None:
    with pytest.raises(RuntimeError):
        asyncio.run(pair_link(_Client(RuntimeError)))
