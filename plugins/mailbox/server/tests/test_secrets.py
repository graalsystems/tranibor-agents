# SPDX-License-Identifier: Apache-2.0
"""The password goes to the two mail servers and nowhere else."""

from __future__ import annotations

import base64
import json
import logging

import pytest
from starlette.testclient import TestClient

from tranibor_mailbox.app import build_app, configure_logging
from tranibor_mailbox.config import Settings
from tranibor_mailbox.errors import Refused

from .conftest import Net, mcp_of, send, settings_for
from .servers import PASSWORD

WRONG = "wrong-app-password-9"


async def test_the_password_is_in_no_log(net: Net, capsys: pytest.CaptureFixture[str]) -> None:
    """Both servers echo what they are sent when they refuse: none of it comes back, nor is logged."""
    handlers, level = logging.getLogger().handlers[:], logging.getLogger().level
    configure_logging()
    logging.getLogger().setLevel(logging.DEBUG)
    said: list[str] = []
    try:
        for password in (WRONG, PASSWORD):
            mcp = mcp_of(net.runtime(password=password))
            for tool, arguments in (("list_messages", {}), ("send_message", send())):
                result = await mcp.raw(tool, arguments)
                said.append(result.model_dump_json())
                assert result.is_error is (password == WRONG)
    finally:
        logging.getLogger().handlers[:] = handlers
        logging.getLogger().setLevel(level)
    # The sender's side alone, since a send stops at the mailbox when that one refuses.
    with pytest.raises(Refused, match="sign in") as refused:
        net.runtime(password=WRONG).tools.outbox.send("a@b.example", ["c@d.example"], b"Subject: x\r\n\r\nx")
    out = "".join(capsys.readouterr()) + "".join(said) + str(refused.value) + repr(refused.value.__cause__)
    assert "tool_refused" in out  # the logs were captured
    for secret in (WRONG, PASSWORD):
        plain = base64.b64encode(f"\0{settings_for().address}\0{secret}".encode()).decode()
        assert secret not in out and plain not in out
    assert any("sign in" in json.dumps(s) for s in said)


def test_the_password_is_in_no_printed_setting_nor_start_refusal() -> None:
    env = {
        "MAILBOX_ADDRESS": "a@b.example",
        "MAILBOX_PASSWORD": PASSWORD,
        "MAILBOX_IMAP": f"imaps://a:{PASSWORD}@h.example.com",
        "MAILBOX_SMTP": "smtps://h.example.com",
    }
    with pytest.raises(ValueError, match="MAILBOX_IMAP") as refused:
        Settings.from_env(env)
    assert PASSWORD not in str(refused.value)
    settings = Settings.from_env({**env, "MAILBOX_IMAP": "imaps://h.example.com", "TRANIBOR_SERVER_TOKEN": "t"})
    assert PASSWORD not in repr(settings) and PASSWORD not in settings.model_dump_json()
    with TestClient(build_app(settings)) as client:
        assert PASSWORD not in client.get("/healthz").text
