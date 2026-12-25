# SPDX-License-Identifier: Apache-2.0
"""The BoondManager simulator against the shapes recorded on the real service (`scripts/contract_check.py`).

This server has no HTTP fake of its own: the one that answers requests is the optional simulator
`boondmanager_mock` (see `test_api_engine.py`). Without it, or without a recording, the test is skipped."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from tranibor_boondmanager.engines.boond_client import JWT_HEADER_NAME, build_client_jwt


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[4] / "scripts" / "contract_check.py"
    spec = importlib.util.spec_from_file_location("contract_check", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load()
CONNECTOR = check.CONNECTORS["boondmanager"]
ENV = {
    "BOOND_CONTRACT_USER_TOKEN": "mock-user-token",
    "BOOND_CLIENT_TOKEN": "mock-client-token",
    "BOOND_CLIENT_KEY": "mock-client-key",
}


def test_the_check_signs_as_the_server_does() -> None:
    expected = build_client_jwt("mock-user-token", "mock-client-token", "mock-client-key")
    assert CONNECTOR.headers(ENV) == {JWT_HEADER_NAME: expected}


def test_the_simulator_answers_nothing_the_real_service_did_not() -> None:
    real = check.recorded(CONNECTOR)
    if real is None:
        pytest.skip("no recording of the real service yet: scripts/contract_check.py boondmanager --record")
    os.environ.setdefault("BOOND_MOCK_ADMIN_ENABLED", "true")
    mock = pytest.importorskip("boondmanager_mock.main")

    async def read() -> dict[str, dict[str, list[str]]]:
        transport = httpx.ASGITransport(app=mock.app)
        async with httpx.AsyncClient(base_url="https://boond.example/api/", transport=transport) as client:
            found, _ = await check.shapes(CONNECTOR, client, CONNECTOR.headers(ENV), date.today())
            return dict(found)

    differences = [
        f"{probe}: {line}"
        for probe, shape in asyncio.run(read()).items()
        for line in check.invented(real.get(probe, {}), shape)
    ]
    assert not differences, "\n".join(differences)
