# SPDX-License-Identifier: Apache-2.0
"""The level-1 eval of every agent, played as the core's installer plays it.

`tranibor plugin validate` reads an eval suite's shape only; the installer (`plugin_installer._evals`)
also renders the agent's instructions and checks the suite's `must_contain` / `must_not_contain` against
them, and refuses the plugin when one fails (a phrase broken by a line wrap is enough). This replays that
check for every plugin of the repository, so the CI catches it before a publication does. Needs the core
(`TRANIBOR_CORE`, as the other tests here).
"""

from __future__ import annotations

import pathlib

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SUITES = sorted(
    p
    for p in (ROOT / "plugins").glob("*/evals/*.yaml")
    if (yaml.safe_load(p.read_text()) or {}).get("kind", "agent") != "conversation"
    and (p.parent.parent / "agents" / f"{(yaml.safe_load(p.read_text()) or {}).get('agent')}.yaml").exists()
)


@pytest.mark.parametrize("path", SUITES, ids=lambda p: f"{p.parent.parent.name}/{p.stem}")
def test_the_eval_suite_holds_on_the_plugins_own_instructions(path: pathlib.Path) -> None:
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.agent_catalogue.evals import evaluate

    suite = yaml.safe_load(path.read_text())
    agent_file = path.parent.parent / "agents" / f"{suite['agent']}.yaml"
    entry = entry_of(yaml.safe_load(agent_file.read_text()), path.parent.parent.name, "0")
    result = evaluate(suite, agent=entry)
    assert result.passed, f"missing {result.missing}, forbidden {result.forbidden}"
