# SPDX-License-Identifier: Apache-2.0
"""Every skill a plugin ships installs without a second administrator, and its references are reachable.

The core's skill gate (`tranibor_api.services.skill_gate`, ADR 0050) rates each skill a plugin brings when
the plugin is installed: `low` for a `SKILL.md` alone, `medium` with other text files, `high` with a script,
an outbound URL, a credential-like string, an MCP reference or a critical finding of its static scan (a
prompt-injection phrase, hidden Unicode, an encoded blob, a download piped into a shell). A `high` skill
holds the whole plugin until a second administrator approves it, so a checklist that quotes the wrong phrase
or a link added to a reference file changes how the plugin installs. This replays the gate on every skill,
as the installer does, and only the skills listed below may be `high`, each with its reason.

A skill that keeps its detail in `references/` (progressive disclosure: the agent opens a reference only
when the diff or the task calls for it) names every reference from its `SKILL.md`, and every reference it
names exists: a reference nobody names is never read, and a name with no file sends the agent nowhere.

Run from a core checkout, as the `templates` job of CI does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/tests
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
SKILLS = sorted(p for p in PLUGINS.glob("*/skills/*") if (p / "SKILL.md").is_file())

#: Skills the gate rates `high`, by `<plugin>/<skill>`, and why that is accepted.
HIGH_RISK = {
    "software-delivery/madr-4": "links to MADR's site and repository (README: installs after a second administrator)",
    "procurement/reading-supplier-offers": "quotes an injection phrase as the example to refuse (to be reworded)",
    "procurement/writing-comparison-memos": "quotes an injection phrase as the example to refuse (to be reworded)",
}

REFERENCE = re.compile(r"references/[A-Za-z0-9_.-]+\.md")


def skill_id(skill: Path) -> str:
    return f"{skill.parent.parent.name}/{skill.name}"


def files_of(skill: Path) -> dict[str, str]:
    return {str(p.relative_to(skill)): p.read_text() for p in sorted(skill.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("skill", SKILLS, ids=skill_id)
def test_the_gate_rates_the_skill_below_high_unless_listed(skill: Path) -> None:
    from tranibor_api.services.skill_gate import assess

    assessment = assess(files_of(skill))
    if skill_id(skill) in HIGH_RISK:
        assert assessment.risk == "high", f"{skill_id(skill)} is no longer high: remove it from HIGH_RISK"
        return
    raising = [f.as_dict() for f in assessment.findings if f.code != "licence_missing"]
    assert assessment.risk != "high", f"{skill_id(skill)} would wait for a second administrator: {raising}"


@pytest.mark.parametrize("skill", SKILLS, ids=skill_id)
def test_every_reference_is_named_by_the_skill_and_exists(skill: Path) -> None:
    named: set[str] = set()
    for text in files_of(skill).values():
        named.update(REFERENCE.findall(text))
    # `SKILL.md` may name a reference by its bare file name in a list of siblings (`lang-go.md`).
    entry = (skill / "SKILL.md").read_text()
    shipped = {str(p.relative_to(skill)) for p in (skill / "references").glob("*.md")}
    unnamed = sorted(r for r in shipped if r not in entry and Path(r).name not in entry)
    missing = sorted(r for r in named if not (skill / r).is_file())
    assert not unnamed, f"{skill_id(skill)}: references nobody names: {unnamed}"
    assert not missing, f"{skill_id(skill)}: references named but missing: {missing}"
