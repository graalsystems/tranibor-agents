# SPDX-License-Identifier: Apache-2.0
"""The network the core opens to each `documents` provider's server, from the core's own `egress_of`.

Both providers declare `egress.from_fields` (the schema allows `hosts` or `from_fields`, never both, and a field gives one
`https` address), so what is reachable is exactly what the connector's configuration names. Run against the core the
tests are given (`TRANIBOR_CORE`), as the other tests that read it are; skipped where the core's API is not importable.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

plugin_servers = pytest.importorskip("tranibor_api.services.plugin_servers")

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"


def server(plugin: str) -> dict[str, object]:
    loaded = yaml.safe_load((PLUGINS / plugin / "servers" / f"{plugin}.yaml").read_text())
    assert isinstance(loaded, dict)
    return loaded


def egress(plugin: str, config: dict[str, object]) -> list[tuple[str, int]]:
    return list(plugin_servers.egress_of(server(plugin), config))


def test_confluence_reaches_the_configured_site_and_nothing_else() -> None:
    assert egress("documents-confluence", {"base_url": "https://contoso.atlassian.net/wiki"}) == [
        ("contoso.atlassian.net", 443)
    ]
    assert egress("documents-confluence", {}) == [], "an unconfigured connector reaches nothing"


def test_sharepoint_reaches_graph_and_only_the_tenant_hosts_that_are_set() -> None:
    graph = ("graph.microsoft.com", 443)
    base = {"graph_url": "https://graph.microsoft.com"}
    assert egress("documents-sharepoint", base) == [graph]
    both = {
        **base,
        "sharepoint_url": "https://contoso.sharepoint.com",
        "onedrive_url": "https://contoso-my.sharepoint.com",
    }
    assert egress("documents-sharepoint", both) == sorted(
        [graph, ("contoso.sharepoint.com", 443), ("contoso-my.sharepoint.com", 443)]
    )
    assert egress("documents-sharepoint", {}) == [], (
        "a connector set up under 0.1.0 has no graph_url until it is set"
    )
