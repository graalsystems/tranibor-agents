# SPDX-License-Identifier: Apache-2.0
"""An agent is told the name the runner gives a knowledge base's index: `index.md`.

A sandbox's file system tells upper case from lower case: an agent told to read `INDEX.md` finds nothing and
may work without the organisation's conventions."""

from __future__ import annotations

from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"


def test_no_agent_or_skill_names_the_index_in_upper_case() -> None:
    texts = [*PLUGINS.glob("*/agents/*.yaml"), *PLUGINS.glob("*/skills/*/SKILL.md"), *PLUGINS.glob("*/templates/**/*.yaml")]
    assert texts
    wrong = [str(p.relative_to(PLUGINS)) for p in texts if "INDEX.md" in p.read_text(encoding="utf-8")]
    assert not wrong, f"name `index.md`, as the runner writes it: {wrong}"
