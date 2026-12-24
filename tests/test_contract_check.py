# SPDX-License-Identifier: Apache-2.0
"""`scripts/contract_check.py`: it keeps no value, reads only, and says where a fake and a service differ."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("contract_check", ROOT / "scripts" / "contract_check.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load()

ANSWER = {
    "items": [
        {
            "id": 918244,
            "label": "SECRET-LABEL",
            "amount": "12.50",
            "by_person": {"camille@example.com": "SECRET-VALUE", "4f1c2a9e-1111-2222-3333-444455556666": 1},
        }
    ]
}


def test_no_value_and_no_identifier_used_as_a_key_is_kept() -> None:
    shape = check.shape_of(ANSWER)
    written = json.dumps(shape)
    for value in ("SECRET", "918244", "12.50", "camille", "4f1c2a9e"):
        assert value not in written
    assert shape["$.items[].id"] == ["number"]
    assert shape["$.items[].by_person.*"] == ["number", "string"]


def test_a_fake_that_invents_a_field_or_a_type_is_named() -> None:
    real = check.shape_of({"items": [{"id": 1, "total": "1.00", "attachments": []}]})
    fake = check.shape_of({"items": [{"id": 1, "total": 1.0, "file_url": "x", "attachments": [{"name": "a"}]}]})
    found = "\n".join(check.invented(real, fake))
    assert "$.items[].total: the fake answers number, the service string" in found
    assert "$.items[].file_url: the fake answers it, the service does not" in found
    assert "attachments[]" not in found, "a list the service answered empty cannot be judged"
    assert check.invented(real, real) == []


def test_a_field_gone_from_the_service_is_named() -> None:
    before = check.shape_of({"items": [{"id": 1, "total": "1.00"}]})
    assert check.lost(before, check.shape_of({"items": [{"id": 2}]})) == ["$.items[].total: gone"]
    assert check.lost(before, check.shape_of({"items": []})) == [], "an empty list says nothing"


@pytest.mark.parametrize("name", sorted(check.CONNECTORS))
def test_without_credentials_nothing_is_sent(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("a request was sent")

    assert asyncio.run(check.run(name, True, {}, httpx.MockTransport(refuse))) == 0
    assert "skipped, nothing was sent" in capsys.readouterr().out


def test_a_run_only_reads_and_prints_no_value(capsys: pytest.CaptureFixture[str]) -> None:
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.method)
        return httpx.Response(200, json={"items": [{"id": 77, "label": "SECRET-LABEL"}]})

    env = {"PENNYLANE_API_TOKEN": "SECRET-TOKEN"}
    assert asyncio.run(check.run("pennylane", False, env, httpx.MockTransport(answer))) == 0
    assert set(sent) == {"GET"}
    assert "SECRET" not in capsys.readouterr().out


def test_a_refused_request_says_its_status_and_nothing_of_the_body(capsys: pytest.CaptureFixture[str]) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(403, json={"error": "SECRET-DETAIL"}))
    assert asyncio.run(check.run("pennylane", False, {"PENNYLANE_API_TOKEN": "t"}, transport)) == 2
    out = capsys.readouterr().out
    assert "403" in out and "SECRET" not in out
