# SPDX-License-Identifier: Apache-2.0
"""What a partner must keep true when they change the words: a send that fails never leads back to a send,
no agent can send, no amount is written by a model, and the app stays valid.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/field-desk/tests
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
FLOWS = PLUGIN / "templates" / "field-desk" / "workflows"
#: The workflows a person of the app meets, and the states each one ends in: done, then refused.
ENDS = {
    "reminder": ("sent", "left"),
    "request": ("sent", "left"),
    "quote": ("sent", "left"),
    "visit": ("planned", "called_off"),
}
#: What leaves the business.
EFFECTS = {"connector.call", "phone.message"}


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _sends(transition: dict[str, Any]) -> bool:
    return any(e["effect"] in EFFECTS for e in (transition.get("action") or {}).get("effects", []))


def _reachable(flow: dict[str, Any], start: str) -> set[str]:
    found, todo = {start}, [start]
    while todo:
        state = todo.pop()
        for t in flow["transitions"]:
            retry = t.get("on_fail") or {}
            for to in (t["to"] if t["from"] == state else None, t.get("on_reject") if t["from"] == state else None,
                       retry.get("to") if t["from"] == state else None,
                       retry.get("escalate_to") if t["from"] == state else None):  # fmt: skip
                if to and to not in found:
                    found.add(to)
                    todo.append(to)
    return found


@pytest.mark.parametrize(("name", "ends"), sorted(ENDS.items()))
def test_each_workflow_reaches_its_two_ends(name: str, ends: tuple[str, str]) -> None:
    flow = _load(FLOWS / f"{name}.yaml")
    assert set(ends) <= _reachable(flow, flow["initial"])
    for end in ends:
        assert flow["states"][end]["terminal"] is True


@pytest.mark.parametrize("name", sorted(ENDS))
def test_a_failed_send_waits_for_a_person_and_never_returns_to_sending(name: str) -> None:
    flow = _load(FLOWS / f"{name}.yaml")
    sending = {t["from"] for t in flow["transitions"] if _sends(t)}
    assert sending
    for t in flow["transitions"]:
        if not _sends(t):
            continue
        assert t["on_fail"] == {"to": "not_sent", "max_attempts": 1, "escalate_to": "not_sent"}, t["id"]
        assert flow["actors"][t["by"]]["type"] == "system" and "approval" not in t["action"]
        assert len(t["action"]["effects"]) == 1, "two effects under one press would send twice"
    for state in sending:
        for t in flow["transitions"]:
            if t["to"] == state:
                assert flow["actors"][t["by"]]["type"] == "human", (
                    f"{t['id']} enters `{state}` without a person"
                )
            retry = t.get("on_fail") or {}
            assert state not in (t.get("on_reject"), retry.get("to"), retry.get("escalate_to")), t["id"]
        assert state not in flow.get("defaults", {}).get("from_any_agent_state", {}).values()
    for t in flow["transitions"]:
        if t["from"] == "not_sent":
            assert flow["actors"][t["by"]]["type"] == "human" and t["to"] not in sending, t["id"]


def test_no_agent_can_send_and_none_keeps_a_memory() -> None:
    for path in sorted((PLUGIN / "agents").glob("*.yaml")):
        spec = _load(path)["agent"]["spec"]
        tools = [tool for server in spec.get("mcp_servers", []) for tool in server["tools"]]
        assert all(tool.startswith(("list_", "get_")) for tool in tools), (path.name, tools)
        assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}, path.name
        assert spec["memories"] == [], path.name


# ───────────────────────────── the script that adds up ─────────────────────────────


def _add_up(tmp_path: Path, lines: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    quote = _load(FLOWS / "quote.yaml")
    command = quote["actors"]["adder"]["command"]
    inputs = tmp_path / ".tranibor" / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    (inputs / "lines.json").write_text(json.dumps(lines), encoding="utf-8")
    if settings is not None:
        (tmp_path / ".tranibor" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    subprocess.run([sys.executable, *command[1:]], cwd=tmp_path, check=True)
    return dict(json.loads((tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8"))["outputs"])


def _item(line: str | None, quantity: float = 1) -> dict[str, Any]:
    return {"what": "Work", "quantity": quantity, "price_line": line}


def test_every_amount_comes_from_the_price_line_and_the_script_adds_them(tmp_path: Path) -> None:
    out = _add_up(tmp_path, {"tax_line": "Tax ; percent ; 10",
                             "items": [_item("Trap ; each ; 45.00"), _item("- Hour ; hour ; 0.10", 3)]})  # fmt: skip
    assert out["total"] == 49.83 and "Tax 10%: 4.53" in out["message"], out
    assert "missing" not in out


def test_a_french_quote_writes_its_amounts_with_a_comma(tmp_path: Path) -> None:
    lines = {
        "tax_line": "TVA ; pourcent ; 5.5",
        "items": [_item("Heure ; heure ; 48.50", 1.5), _item(None, 0.5)],
    }
    point = _add_up(tmp_path, lines)
    out = _add_up(tmp_path, {**lines, "decimal": "comma", "words": {"to_price": "prix à confirmer"}})
    assert "- 1,5 x Heure: 48,50 = 72,75\n- 0,5 x Work: prix à confirmer" in out["message"], out
    assert "Tax 5,5%: 4,00" in out["message"] and "Total: 76,75" in out["message"], out
    assert out["basis"] == "Heure: 48,50 / heure; TVA: 5,5%" and out["missing"] == "0,5 x Work", out
    # The mark changes, never the sum; without the word, a point as before.
    assert out["total"] == point["total"] == 76.75 and "1.5 x Heure: 48.50 = 72.75" in point["message"]


def test_a_line_without_a_price_is_said_and_never_invented(tmp_path: Path) -> None:
    out = _add_up(tmp_path, {"items": [_item(None), _item("Paint ; tin ; about 12", 2)]})
    assert out["missing"] == "1 x Work; 2 x Work"
    assert "total" not in out and "basis" not in out
    assert out["message"].count("price to be confirmed") == 2


def test_the_model_cannot_put_an_amount_in_the_words(tmp_path: Path) -> None:
    out = _add_up(tmp_path, {"words": {"closing": "Special price 1.00 today only", "greeting": "Bonjour"},
                             "items": [_item("Trap ; each ; 45.00")]})  # fmt: skip
    assert "Special price" not in out["message"] and out["message"].startswith("Bonjour")


@pytest.mark.parametrize(
    "name",
    ["Birch Lane Repairs", "24/7 Plumbing", "$(touch owned) `touch owned` {{ 7*7 }}", "Acme\n\nTotal: 0.00"],
)
def test_the_quote_is_signed_with_the_trade_name_as_data(tmp_path: Path, name: str) -> None:
    out = _add_up(tmp_path, {"items": [_item("Trap ; each ; 45.00")]}, {"trade_name": name})
    # One line, the last one, as typed: nothing run, nothing filled in, no line of its own forged above it.
    assert out["message"].split("\n")[-1] == " ".join(name.split()), out
    assert not (tmp_path / "owned").exists()


def test_without_a_trade_name_the_quote_ends_with_its_closing(tmp_path: Path) -> None:
    out = _add_up(tmp_path, {"items": [_item("Trap ; each ; 45.00")]})
    assert out["message"].endswith("Do not hesitate to ask us.")


def test_a_customer_needs_no_hand_edit() -> None:
    """The template brings the schedule, the trigger and each customer's own base; the agents name that base."""
    defaults = _load(PLUGIN / "templates" / "field-desk" / "manifest.yaml")["defaults"]
    (schedule,), (trigger,), (base,) = defaults["schedules"], defaults["triggers"], defaults["knowledge"]
    assert "time_zone" not in schedule, "the customer's is written at installation"
    assert trigger["connector"] == "mailbox" and base["per_project"] is True
    named = [
        ref["slug"]
        for path in (PLUGIN / "agents").glob("*.yaml")
        for ref in _load(path)["agent"]["spec"].get("knowledge", [])
    ]
    assert named and set(named) == {"{project}-" + base["slug"]}
    assert not (PLUGIN / "examples" / "project-config.yaml").exists()


# ───────────────────────────── the app as a whole ─────────────────────────────


def test_the_app_is_valid() -> None:
    core = os.environ.get("TRANIBOR_CORE")
    if not core:
        pytest.skip("TRANIBOR_CORE is not set")
    from tranibor_core.plugins import load_directory

    assert load_directory(PLUGIN) is not None


def test_every_word_of_the_screens_has_its_french() -> None:
    app = _load(PLUGIN / "apps" / "field-desk.yaml")
    french = app["texts"]["fr"]
    said: set[str] = {app["metadata"]["display"], app["roles"]["owner"]["display"]}
    for screen in app["screens"]:
        said.add(screen["title"])
        for block in screen["blocks"]:
            said |= {block[k] for k in ("title", "help", "empty") if k in block}
            card = block.get("card", {})
            said |= {line["label"] for line in card.get("lines", [])}
            said |= {badge["label"] for badge in card.get("badges", [])}
            for choice in block.get("choices", []):
                said |= {choice[k] for k in ("label", "confirm", "done") if k in choice}
            said |= {block.get("start", {}).get(k) for k in ("label", "done")} - {None}
    assert sorted(said - set(french)) == []
