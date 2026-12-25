# SPDX-License-Identifier: Apache-2.0
"""The fake against the shapes recorded on the real service (`scripts/contract_check.py`, repository root)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from tranibor_pennylane.fake import TODAY, TOKEN, FakePennylane


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[4] / "scripts" / "contract_check.py"
    spec = importlib.util.spec_from_file_location("contract_check", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load()
CONNECTOR = check.CONNECTORS["pennylane"]


def _fake() -> tuple[httpx.MockTransport, dict[str, str], date]:
    return httpx.MockTransport(FakePennylane()), {"Authorization": f"Bearer {TOKEN}"}, date.fromisoformat(TODAY)


def _answers() -> dict[str, dict[str, list[str]]]:
    transport, headers, today = _fake()

    async def read() -> dict[str, dict[str, list[str]]]:
        async with httpx.AsyncClient(
            base_url="https://app.pennylane.com/api/external/v2/", transport=transport
        ) as client:
            found, _ = await check.shapes(CONNECTOR, client, headers, today)
            return dict(found)

    return asyncio.run(read())


def test_the_fake_answers_every_request_of_the_check() -> None:
    assert _answers(), "a probe the fake refuses raises"


def test_the_fake_answers_nothing_the_real_service_did_not() -> None:
    real = check.recorded(CONNECTOR)
    if real is None:
        pytest.skip("no recording of the real service yet: scripts/contract_check.py pennylane --record")
    differences = [
        f"{probe}: {line}" for probe, shape in _answers().items() for line in check.invented(real.get(probe, {}), shape)
    ]
    assert not differences, "\n".join(differences)
