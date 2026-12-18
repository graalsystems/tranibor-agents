# SPDX-License-Identifier: Apache-2.0
"""BoondManager rows to the shapes of `crm/crm@1` (`plugins/crm/profiles/crm.yaml`). Pure functions.

A contact is a person, and the profile carries little about them: a name, a job title, a department and the work
e-mail (`email1`). A Boond contact row also holds phones, other e-mails, a civility, a town and social networks: no
function here reads them. An action is the CRM's only when it is on a contact or an opportunity (`dependsOn`); the
same table holds the actions of candidates and resources, which belong to recruitment and HR (`CRM_SUBJECTS`).

Statuses, stages and action types are each tenant's dictionary (`/application/dictionary`, `setting.state.<entity>`
and `setting.action.<entity>`), so they are answered as the tenant's `{code, label}`. An opportunity's `outcome` is
mapped from its stage code (`OPPORTUNITY_OUTCOME`, `BOOND_OPPORTUNITY_OUTCOMES`).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .mapping import _amount, _day, _int, _text, currency, full_name

Row = Mapping[str, Any]

#: The `dependsOn` types of an action that belong to the CRM; every other (candidate, resource, project, order...) is
#: left out of every answer.
CRM_SUBJECTS = ("contact", "opportunity")
#: What an opportunity's stage means. BoondManager's own default stages number won 1 and lost 2, and a production
#: tenant keeps those two codes (measured 2026-12-18); every other stage is still `open` unless the tenant's map
#: (`BOOND_OPPORTUNITY_OUTCOMES`) says it is `abandoned` (or anything else).
OPPORTUNITY_OUTCOME: Mapping[int, str] = {1: "won", 2: "lost"}
OUTCOMES = ("open", "won", "lost", "abandoned")
#: The longest text the profile returns or takes (an activity's text, an opportunity's description).
MAX_BODY = 8000
MAX_TITLE = 200
#: The line an activity logged by the platform ends with: a digest of the action's idempotency key (hex, so no
#: character of the key can break the line), so a replay after a restart finds the activity in BoondManager, and
#: `delete_activity` deletes only what the platform logged.
MARKER = "tranibor-action:"
#: Found anywhere in the text, the last one winning: a system that stores the text as HTML may wrap the line.
_MARKER_LINE = re.compile(r"(?:\r?\n)*\[" + re.escape(MARKER) + r"([0-9a-f]{32})\]")


def key_digest(action_key: str) -> str:
    return hashlib.sha256(action_key.encode()).hexdigest()[:32]


def marker_line(action_key: str) -> str:
    return f"[{MARKER}{key_digest(action_key)}]"


def marked_key(text: str | None) -> str | None:
    """The digest of the action key an activity's text carries (`key_digest`), if the platform logged it."""
    found = _MARKER_LINE.findall(text or "")
    return found[-1] if found else None


def without_marker(text: str | None) -> str | None:
    if text is None:
        return None
    return _MARKER_LINE.sub("", text).rstrip() or None


def outcome_of(code: Any, outcomes: Mapping[int, str]) -> str:
    key = _int(code)
    return outcomes.get(key, "open") if key is not None else "open"


def codes_with_outcome(outcomes: Mapping[int, str], wanted: str, known: list[int]) -> list[int]:
    """The stage codes whose outcome is `wanted`, among the codes the tenant declares (`known`)."""
    return sorted(code for code in known if outcomes.get(code, "open") == wanted)


@dataclass(frozen=True)
class Dictionary:
    """The tenant's words: state labels per entity, the action types a person may log per entity."""

    states: dict[str, dict[int, str]] = field(default_factory=dict)
    action_types: dict[str, list[tuple[int, str]]] = field(default_factory=dict)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> Dictionary:
        setting = ((body.get("data") or {}).get("setting")) or {}
        states: dict[str, dict[int, str]] = {}
        for entity, entries in (setting.get("state") or {}).items():
            if isinstance(entries, list):
                states[entity] = {
                    int(e["id"]): str(e.get("value") or e["id"])
                    for e in entries
                    if isinstance(e, Mapping) and _int(e.get("id")) is not None
                }
        types: dict[str, list[tuple[int, str]]] = {}
        for entity, entries in (setting.get("action") or {}).items():
            if isinstance(entries, list):
                types[entity] = [
                    (int(e["id"]), str(e.get("value") or e["id"]))
                    for e in entries
                    if isinstance(e, Mapping) and _int(e.get("id")) is not None and e.get("isEnabled", True)
                ]
        return cls(states=states, action_types=types)

    def coded(self, entity: str, code: Any) -> dict[str, str] | None:
        key = _int(code)
        if key is None:
            return None
        return {"code": str(key), "label": self.states.get(entity, {}).get(key, str(key))}

    def action_type(self, code: Any) -> dict[str, str]:
        key = _int(code)
        label = next(
            (name for entries in self.action_types.values() for number, name in entries if number == key), None
        )
        return {"code": str(code), "label": label or str(code)}

    def all_action_types(self, entity: str) -> list[dict[str, str]]:
        return [{"id": str(number), "label": name} for number, name in self.action_types.get(entity, [])]


def ref(identifier: Any, name: str | None = None) -> dict[str, Any] | None:
    if identifier is None or str(identifier) in ("", "0"):
        return None
    out: dict[str, Any] = {"id": str(identifier)}
    if name:
        out["name"] = name
    return out


def owner_of(row: Row | None, identifier: Any) -> dict[str, Any] | None:
    """The account manager: a resource, named when the caller may read it."""
    out = ref(identifier, full_name(row) if row is not None else None)
    if out is not None and row is not None and (email := _text(row.get("email1"))):
        out["email"] = email
    return out


def _put(out: dict[str, Any], key: str, value: Any) -> None:
    if value is not None and value != "":
        out[key] = value


def _capped(value: Any, limit: int) -> str | None:
    text = _text(value)
    return text[:limit] if text else None


def company(row: Row, words: Dictionary, owner: Row | None) -> dict[str, Any]:
    out: dict[str, Any] = {"id": str(row["id"]), "name": _text(row.get("name")) or str(row["id"])}
    _put(out, "status", words.coded("company", row.get("state")))
    _put(out, "city", _text(row.get("town")))
    _put(out, "country", _text(row.get("country")))
    _put(out, "website", _text(row.get("website")))
    _put(out, "owner", owner_of(owner, row.get("main_manager_id")))
    _put(out, "created_on", _day(row.get("creation_date")))
    _put(out, "updated_on", _day(row.get("update_date")))
    return out


def contact(row: Row, words: Dictionary, company_row: Row | None, owner: Row | None) -> dict[str, Any]:
    name = full_name(row) or str(row["id"])
    out: dict[str, Any] = {"id": str(row["id"]), "name": name}
    _put(out, "first_name", _text(row.get("first_name")))
    _put(out, "last_name", _text(row.get("last_name")))
    _put(out, "company", ref(row.get("company_id"), _text(company_row.get("name")) if company_row else None))
    _put(out, "job_title", _text(row.get("function")))
    _put(out, "department", _text(row.get("department")))
    _put(out, "email", _text(row.get("email1")))
    _put(out, "status", words.coded("contact", row.get("state")))
    _put(out, "owner", owner_of(owner, row.get("main_manager_id")))
    _put(out, "updated_on", _day(row.get("update_date")))
    return out


def opportunity(
    row: Row,
    words: Dictionary,
    outcomes: Mapping[int, str],
    company_row: Row | None,
    contact_row: Row | None,
    owner: Row | None,
    *,
    description: Any = None,
) -> dict[str, Any]:
    stage = words.coded("opportunity", row.get("state")) or {"code": "", "label": "unknown"}
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "title": _text(row.get("title")) or _text(row.get("reference")) or str(row["id"]),
        "stage": stage,
        "outcome": outcome_of(row.get("state"), outcomes),
    }
    _put(out, "reference", _text(row.get("reference")))
    _put(out, "company", ref(row.get("company_id"), _text(company_row.get("name")) if company_row else None))
    _put(out, "contact", ref(row.get("contact_id"), full_name(contact_row) if contact_row else None))
    iso = currency(row.get("currency"))
    if row.get("turnover_estimated_excluding_tax") is not None:
        out["estimated_amount"] = {"amount": _amount(row["turnover_estimated_excluding_tax"]), "currency": iso}
    if row.get("turnover_weighted_excluding_tax") is not None:
        out["weighted_amount"] = {"amount": _amount(row["turnover_weighted_excluding_tax"]), "currency": iso}
    _put(out, "start_date", _day(row.get("start_date")))  # Boond also says "immediate": no date then
    _put(out, "created_on", _day(row.get("creation_date")))
    _put(out, "updated_on", _day(row.get("update_date")))
    _put(out, "owner", owner_of(owner, row.get("main_manager_id")))
    _put(out, "description", _capped(description, MAX_BODY))
    return out


def is_crm_action(row: Row) -> bool:
    return str(row.get("depends_on_type") or "") in CRM_SUBJECTS


def activity(row: Row, words: Dictionary, company_row: Row | None, author: Row | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "date": _day(row.get("start_date")) or _day(row.get("creation_date")) or "",
        "type": words.action_type(row.get("type_of")),
        "about": {"kind": str(row["depends_on_type"]), "id": str(row["depends_on_id"])},
    }
    _put(out, "company", ref(row.get("company_id"), _text(company_row.get("name")) if company_row else None))
    _put(out, "title", _capped(row.get("title"), MAX_TITLE))
    _put(out, "text", _capped(without_marker(row.get("text")), MAX_BODY))
    _put(out, "author", owner_of(author, row.get("created_by_id") or row.get("main_manager_id")))
    return out
