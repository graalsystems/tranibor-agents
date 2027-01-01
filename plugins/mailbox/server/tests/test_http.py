# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: the platform's token, the three ways a call fails, and a call that carries a file."""

from __future__ import annotations

import base64
import dataclasses
from typing import Any

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from tranibor_mailbox.app import Runtime, build_app
from tranibor_mailbox.config import Settings

from .conftest import KEY, Net, send, settings_for

TOKEN = "platform-token-for-tests"
BASE = "http://mailbox.tranibor-plugins.svc:8080"
HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
FAKE = {"MAILBOX_FAKE": "1"}


def client(settings: Settings, runtime: Runtime | None = None) -> TestClient:
    settings = settings.model_copy(update={"server_token": SecretStr(TOKEN)})
    return TestClient(build_app(settings, runtime), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"})


def call(http: TestClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    response = http.post("/mcp", headers=HEADERS, json=body)
    assert response.status_code == 200, response.text
    return dict(response.json())


@pytest.mark.parametrize("authorization", ["", f"Bearer {TOKEN}x", TOKEN, "Bearer "])
def test_mcp_without_the_platform_token_is_refused(authorization: str) -> None:
    with client(Settings.from_env(FAKE)) as http:
        response = http.post("/mcp", headers={**HEADERS, "Authorization": authorization}, json={})
        assert response.status_code == 401
        assert http.get("/healthz", headers={"Authorization": ""}).json()["fake"] is True


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (FAKE, {**FAKE, "TRANIBOR_SERVER_TOKEN": ""}):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


def test_the_token_from_an_older_core_s_variable() -> None:
    env = {**FAKE, "CHOREGOS_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as http:
        ok = http.post(
            "/mcp",
            headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert ok.status_code == 200


def test_the_thirty_messages_of_the_fake() -> None:
    with client(Settings.from_env(FAKE)) as http:
        result = call(http, "list_messages", {"after_uid": 0})["result"]
        assert len(result["structuredContent"]["messages"]) == 30


def test_an_unreachable_server_is_a_protocol_error_and_a_refusal_a_tool_error(net: Net) -> None:
    """The platform retries the first and marks the mailbox at once on the second."""
    nobody = dataclasses.replace(net.dialer, port_map=lambda port: 9)
    with client(settings_for(), net.runtime(dialer=nobody)) as http:
        assert "unreachable" in call(http, "list_messages", {})["error"]["message"]
    with client(settings_for(), net.runtime(password="wrong-one")) as http:
        assert call(http, "list_messages", {})["result"]["isError"] is True


def test_a_doubt_over_the_wire(net: Net) -> None:
    net.smtps.drop_after_data = True
    with client(settings_for(), net.runtime()) as http:
        result = call(http, "send_message", send())["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["in_doubt"]["reason"]


def test_a_file_of_10_mib_gets_through() -> None:
    runtime = Runtime(Settings.from_env(FAKE))
    attachment = {
        "name": "plan.bin",
        "media_type": "application/octet-stream",
        "content_base64": base64.b64encode(b"x" * (10 * 1024 * 1024)).decode(),
    }
    with client(runtime.settings, runtime) as http:
        result = call(http, "send_message", send(attachment=attachment, action_key=KEY))["result"]
    assert result["structuredContent"]["attachment_bytes"] == 10 * 1024 * 1024
