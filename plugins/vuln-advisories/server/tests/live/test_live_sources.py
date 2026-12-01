# SPDX-License-Identifier: Apache-2.0
"""The profile's conformance suite and a few facts against the REAL public sources: opt-in, skipped unless
`VULN_ADVISORIES_LIVE=1`.

    VULN_ADVISORIES_LIVE=1 uv run pytest tests/live -q

- It sends about twenty GET requests to the six public hosts of `servers/vuln-advisories.yaml` (the KEV
  catalogue is about 2 MB) and nothing else. `VULN_ADVISORIES_NVD_API_KEY` is used when set.
- The facts it checks are public and stable (CVE-2024-3400 is in the KEV catalogue, CVE-2024-6387 is fixed in
  Ubuntu noble); a source changing its answer fails it, which is the point.
- `TRANIBOR_LIVE_REQUIRED=vuln-advisories` turns the skip into a failure.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest
from tranibor_vulnerability_conformance import AdvisoriesConformance, McpTarget

from tranibor_vuln_advisories.app import Runtime, build_server
from tranibor_vuln_advisories.config import Settings

from ..conftest import DESCRIPTOR, Mcp


def _enabled() -> None:
    if os.environ.get("VULN_ADVISORIES_LIVE") == "1":
        return
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    message = "live sources test not enabled: VULN_ADVISORIES_LIVE=1"
    if wanted & {"vuln-advisories", "all"}:
        pytest.fail(message, pytrace=False)
    pytest.skip(message)


class Counting(httpx.AsyncHTTPTransport):
    def __init__(self) -> None:
        super().__init__()
        self.count = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.count += 1
        return await super().handle_async_request(request)


@pytest.fixture
def live() -> tuple[Runtime, Counting]:
    _enabled()
    key = os.environ.get("VULN_ADVISORIES_NVD_API_KEY", "")
    transport = Counting()
    settings = Settings.from_env({"VULN_ADVISORIES_NVD_API_KEY": key} if key else {})
    return Runtime(settings, transport=transport), transport


@pytest.fixture
def advisories_target(live: tuple[Runtime, Counting]) -> McpTarget:
    runtime, transport = live
    return McpTarget(
        build_server(runtime),
        descriptor_path=DESCRIPTOR,
        unknown_id="CVE-1999-99999",
        upstream_calls=lambda: transport.count,
        scored_id="CVE-2024-6387",
        kev_id="CVE-2024-3400",
        lifecycle=("kubernetes", "1.30.4"),
        unknown_product="no-such-product-tranibor",
    )


class TestLiveAdvisories(AdvisoriesConformance):
    """The same checks as tests/test_conformance.py, over the real sources."""


async def test_public_facts(live: tuple[Runtime, Counting]) -> None:
    mcp = Mcp(build_server(live[0]))
    exploited: dict[str, Any] = (await mcp.call("get_advisory", id="CVE-2024-3400"))["advisory"]
    assert exploited["kev"]["listed"] is True and exploited["cvss"]["base_score"] == 10.0
    assert "unavailable" not in exploited, exploited.get("unavailable")
    ssh: dict[str, Any] = (await mcp.call("get_advisory", id="CVE-2024-6387"))["advisory"]
    noble = [d for d in ssh.get("distributions", []) if d["release"] == "noble" and d["package"] == "openssh"]
    assert noble and noble[0]["status"] == "fixed"
    jose: dict[str, Any] = (await mcp.call("get_advisory", id="GHSA-c5q2-7r4c-mv6g"))["advisory"]
    assert "CVE-2024-28180" in jose["aliases"]
    assert any(a["package"] == "github.com/go-jose/go-jose/v4" and "4.0.1" in a["fixed"] for a in jose["affected"])
