# SPDX-License-Identifier: Apache-2.0
"""Every workflow a template of this catalogue ships is one the engine accepts.

The platform's workflow catalogue reads each of them with the engine's validator and leaves out the one it
refuses, so an administrator installs a plugin and does not see its workflow. `tranibor plugin validate` reads
a template's manifest only: this reads what the manifest ships, as the catalogue does, at the core the CI pins
(`TRANIBOR_REF`), with the installed extensions a deployment has (their gates and step effects).

Run from a core checkout, as the `templates` job of CI does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/tests
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
MANIFESTS = sorted(PLUGINS.glob("*/templates/*/manifest.yaml"))


@functools.cache
def _core() -> tuple[Any, Any]:
    """`(shipped_workflows, parse_workflow)`, the extensions loaded once."""
    adapters = pytest.importorskip("tranibor_adapters", reason="run from a core checkout")
    templates = pytest.importorskip("tranibor_api.services.templates", reason="run from a core checkout")
    from tranibor_core import parse_workflow

    adapters.load_extensions()
    return templates.shipped_workflows, parse_workflow


def _shipped(manifest: Path) -> list[str]:
    """The workflow files a manifest ships (`template:<core>` references are the core's own)."""
    defaults = (yaml.safe_load(manifest.read_text()) or {}).get("defaults") or {}
    refs = defaults.get("workflows") or ([defaults["workflow"]] if defaults.get("workflow") else [])
    return [str(ref) for ref in refs if not str(ref).startswith("template:")]


def test_every_workflow_file_is_shipped_by_its_manifest() -> None:
    """A file no manifest names would escape the check below."""
    assert MANIFESTS
    for manifest in MANIFESTS:
        folder = manifest.parent
        files = {p.relative_to(folder).as_posix() for p in folder.glob("workflows/*.yaml")}
        unshipped = sorted(files - {ref.removeprefix("./") for ref in _shipped(manifest)})
        assert not unshipped, f"{folder.parent.parent.name}: {unshipped} not named by the manifest"


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: f"{p.parents[2].name}/{p.parent.name}")
def test_the_engine_accepts_every_shipped_workflow(manifest: Path) -> None:
    shipped_workflows, parse_workflow = _core()
    content = yaml.safe_load(manifest.read_text())
    refused: dict[str, list[str]] = {}
    for ref, text in shipped_workflows(content, manifest.parent):
        if ref.startswith("template:"):
            continue
        _, report = parse_workflow(text, strict=False, recorded=True)
        if not report.valid:
            refused[ref] = [f"{issue.code} at {issue.path}: {issue.message}" for issue in report.errors]
    assert not refused, refused
