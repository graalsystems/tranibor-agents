# SPDX-License-Identifier: Apache-2.0
"""A profile plugin has a page of its own on the documentation site, and each provider says whose it is.

A profile plugin (ADR 0224 of the core: `contents.profiles`) runs no server, so it has no setup procedure; a
reader who lands on a provider's procedure needs to know that the agent, the template and the evals live in the
profile plugin, and that both are installed. So:

- every profile plugin ships `docs/overview.md`, the page graal.systems publishes as the group's "Overview",
  above its providers' setup pages. Its front matter is flat `key: value` lines (the site's importer reads no
  other YAML): `title`, `sidebar_label` (the group's name), `description`, `profile` (the profile it presents)
  and `provider_labels` (`<provider plugin>: <name>; ...`, the sidebar name of each provider page). The site
  derives which providers belong to the group from the servers' `implements`, never from this page; the labels
  only name them, so every implementation has one and none is invented;
- its links are absolute (`https://`): the page is read on the site, where a path of this repository means
  nothing;
- the procedure of every server that implements a plugin's profile opens, in "Before you start", by saying it is
  a provider of that plugin and which profile it implements.

`docs/` is not in a plugin's `contents`, so it is not packed: the page changes without a new plugin version.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
FLAT = re.compile(r'^[A-Za-z_][\w-]*: (?:"[^"\n]*"|[^"\n]+)$')
LINK = re.compile(r"\]\(([^)\s]+)\)")
REQUIRED = ("title", "sidebar_label", "description", "profile", "provider_labels")


def manifest(plugin: Path) -> dict[str, Any]:
    loaded = yaml.safe_load((plugin / "plugin.yaml").read_text())
    assert isinstance(loaded, dict), plugin
    return loaded


def profile_plugins() -> list[Path]:
    return sorted(
        p
        for p in PLUGINS.iterdir()
        if (p / "plugin.yaml").is_file() and (manifest(p).get("contents") or {}).get("profiles")
    )


def profile_ids(plugin: Path) -> list[str]:
    ids = []
    for ref in manifest(plugin)["contents"]["profiles"]:
        profile = yaml.safe_load((plugin / ref).read_text())
        ids.append(f"{plugin.name}/{profile['name']}@{profile['version']}")
    return ids


def implementations() -> dict[str, list[tuple[Path, dict[str, Any]]]]:
    """Profile id to the (plugin, server) pairs whose server implements it."""
    found: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for plugin in sorted(PLUGINS.iterdir()):
        for path in sorted((plugin / "servers").glob("*.yaml")):
            server = yaml.safe_load(path.read_text())
            for profile in server.get("implements") or []:
                found.setdefault(profile, []).append((plugin, server))
    return found


def overview(plugin: Path) -> tuple[dict[str, str], str]:
    text = (plugin / "docs" / "overview.md").read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{plugin.name}/docs/overview.md: no front matter"
    for line in match.group(1).splitlines():
        assert FLAT.match(line), f"{plugin.name}/docs/overview.md: not a flat `key: value` line: {line!r}"
    front = yaml.safe_load(match.group(1))
    return {k: str(v) for k, v in front.items()}, text[match.end() :]


def labels(front: dict[str, str]) -> dict[str, str]:
    pairs = [item.split(":", 1) for item in front["provider_labels"].split(";") if item.strip()]
    return {name.strip(): label.strip() for name, label in pairs}


def test_there_are_profile_plugins() -> None:
    assert profile_plugins()


@pytest.mark.parametrize("plugin", profile_plugins(), ids=lambda p: p.name)
def test_a_profile_plugin_has_its_overview_page(plugin: Path) -> None:
    assert (plugin / "docs" / "overview.md").is_file(), f"{plugin.name}: docs/overview.md is missing"
    front, body = overview(plugin)
    # `provider_labels` may be empty (`""`) while a profile has no provider yet (v0 of the back-office profiles); it
    # must still be written, and `test_the_overview_names_every_provider_and_only_them` keeps it honest.
    missing = [key for key in REQUIRED if key not in front or (key != "provider_labels" and not front[key])]
    assert not missing, f"{plugin.name}/docs/overview.md: front matter without {missing}"
    assert front["profile"] in profile_ids(plugin), f"{plugin.name}: `profile` is not a profile it declares"
    relative = [target for target in LINK.findall(body) if not target.startswith("https://")]
    assert not relative, f"{plugin.name}/docs/overview.md: links that only mean something here: {relative}"


@pytest.mark.parametrize("plugin", profile_plugins(), ids=lambda p: p.name)
def test_the_overview_names_every_provider_and_only_them(plugin: Path) -> None:
    front, body = overview(plugin)
    providers = {p.name for p, _ in implementations().get(front["profile"], [])}
    assert set(labels(front)) == providers, (
        f"{plugin.name}: provider_labels names {sorted(labels(front))}, the servers that implement "
        f"{front['profile']} are in {sorted(providers)}"
    )
    for provider in providers:
        assert f"`{provider}`" in body, f"{plugin.name}/docs/overview.md never names `{provider}`"


@pytest.mark.parametrize(
    ("profile", "plugin"),
    [(profile, plugin) for profile, pairs in implementations().items() if "/" in profile for plugin, _ in pairs],
    ids=lambda v: v if isinstance(v, str) else v.name,
)
def test_a_providers_procedure_says_whose_provider_it_is(profile: str, plugin: Path) -> None:
    owner = profile.split("/", 1)[0]
    for path in sorted((plugin / "procedures").glob("*.md")):
        before = re.search(r"^## Before you start\n\n(.*?)\n\n", path.read_text(), re.S | re.M)
        assert before, f"{path}: no 'Before you start' paragraph"
        opening = " ".join(before.group(1).split())
        # A server may implement profiles of several plugins (`boondmanager`: time-billing and hr-admin): the opening
        # names the first, and every owner of a profile it implements.
        assert re.match(r"This is the \*\*.+ provider\*\* of the `[a-z0-9-]+` plugin", opening) and (
            f"`{owner}` plugin" in opening
        ), f"{path}: 'Before you start' does not open on the plugin it is a provider of"
        assert f"`{profile}`" in opening, f"{path}: the opening does not name the profile `{profile}`"
