# SPDX-License-Identifier: Apache-2.0
"""What must stay true when the words change: no agent can write, only a person's press leads to a send, a
send that fails never leads back to a send, and nothing starts by itself.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/my-desk/tests
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
FLOWS = PLUGIN / "templates" / "my-desk" / "workflows"
WRITES = {"send_reply", "draft_reply"}
READS = {"list_events_with", "search_mail_with", "list_messages", "read_message"}


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _acts(transition: dict[str, Any]) -> bool:
    return bool((transition.get("action") or {}).get("effects"))


@pytest.mark.parametrize("path", sorted((PLUGIN / "agents").glob("*.yaml")), ids=lambda p: p.stem)
def test_an_agent_only_reads(path: Path) -> None:
    spec = _load(path)["agent"]["spec"]
    assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}
    asked = {tool for server in spec["mcp_servers"] for tool in server["tools"]}
    assert asked and asked <= READS


def test_only_a_press_leads_to_a_send() -> None:
    flow = _load(FLOWS / "mail.yaml")
    actors = flow["actors"]
    assert {a["type"] for a in actors.values()} == {"human", "system"}
    for sending in (t for t in flow["transitions"] if _acts(t)):
        before = [t for t in flow["transitions"] if t["to"] == sending["from"]]
        assert before and all(actors[t["by"]]["type"] == "human" for t in before), sending["id"]
        failed = sending["on_fail"]
        assert failed["max_attempts"] == 1 and failed["to"] == failed["escalate_to"] == "not_sent"
    # From there a person reads the answer again: no send is one press away from a failed one.
    assert {t["to"] for t in flow["transitions"] if t["from"] == "not_sent"} == {"drafted"}


def test_nothing_starts_by_itself() -> None:
    defaults = _load(PLUGIN / "templates" / "my-desk" / "manifest.yaml")["defaults"]
    assert "schedules" not in defaults and "triggers" not in defaults


def test_the_app_says_whose_account_it_uses_and_what_is_not_shown() -> None:
    (need,) = _load(PLUGIN / "apps" / "my-desk.yaml")["needs"]["connectors"]
    assert need["as"] == "person"
    assert set(need["reads"]) == READS and set(need["operations"]) == WRITES
    assert need["unshown"] == {operation: ["message_id"] for operation in WRITES}


def test_what_is_sent_is_the_answer_shown_to_the_address_shown() -> None:
    flow = _load(FLOWS / "mail.yaml")
    screens = _load(PLUGIN / "apps" / "my-desk.yaml")["screens"]
    card = next(b for s in screens for b in s["blocks"] if b["id"] == "to-answer")["card"]
    assert card["email"] == "fields.email" and card["text"] == "fields.answer"
    for sending in (t for t in flow["transitions"] if _acts(t)):
        assert sending["action"]["params"] == {
            "message_id": "{{ fields.message_id }}",
            "to": "{{ fields.email }}",
            "text": "{{ fields.answer }}",
        }
