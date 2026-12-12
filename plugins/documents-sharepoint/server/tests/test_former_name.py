# SPDX-License-Identifier: Apache-2.0
"""The former name, `choregos`, during the window of the core's ADR 0226.

The platform sends the person's token in `X-Tranibor-User-Token` from core 0.30.0, beside the former
`X-Choregos-User-Token`; a core before 0.30.0, which the plugin still supports, sends only the former. The
server reads the new header first, the former when it is absent or empty.
"""

from __future__ import annotations

from typing import Any

from tranibor_documents_sharepoint.app import USER_TOKEN_HEADERS

from .conftest import ALEX_TOKEN, PERSON, Mcp

CALL = {"name": "list_containers", "arguments": {}}


def _sent(mcp: Mcp, headers: dict[str, str]) -> list[str]:
    result = mcp.rpc("tools/call", CALL, headers)
    assert not result.get("isError"), result["content"]
    structured: dict[str, Any] = result["structuredContent"]
    assert structured["items"]
    return [call[0] for call in mcp.fake.calls]


def test_the_new_header_is_read_first_then_the_former() -> None:
    assert USER_TOKEN_HEADERS == ("X-Tranibor-User-Token", "X-Choregos-User-Token")


def test_a_core_before_0_30_0_sends_only_the_former_header(mcp: Mcp) -> None:
    assert _sent(mcp, {"X-Choregos-User-Token": PERSON})


def test_both_headers_the_new_one_wins(mcp: Mcp) -> None:
    _sent(mcp, {"X-Tranibor-User-Token": ALEX_TOKEN, "X-Choregos-User-Token": PERSON})
    assert mcp.fake.calls and mcp.http.app  # served: and as Alex, who sees no Projects-only difference in sites
    names = mcp.rpc("tools/call", CALL, {"X-Tranibor-User-Token": "fake:sam.petit@example.test"})
    assert [i["name"] for i in names["structuredContent"]["items"]] == ["Team"], "Sam is a member of Team only"


def test_an_empty_new_header_falls_back_to_the_former(mcp: Mcp) -> None:
    assert _sent(mcp, {"X-Tranibor-User-Token": "", "X-Choregos-User-Token": PERSON})
