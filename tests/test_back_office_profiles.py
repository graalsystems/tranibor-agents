# SPDX-License-Identifier: Apache-2.0
"""The back-office profiles `time-billing`, `accounting` and `hr-admin` (lot C0), and `crm`, `expenses` and `purchases`,
version 1.

What the profile file cannot say alone is held here, so that removing a guard turns the suite red:

- the file is a profile the core accepts (its own `profile_problems`, the same check `tranibor plugin validate`
  runs) and it lists the tools the lot asked for;
- every write is under `human_approval` and takes the platform's `action_key`, which no `input` mentions;
  `accounting` and `hr-admin` have no write at all;
- no tool is a payment, and no schema, anywhere, has a property named like a bank detail (or a salary);
- the shapes of `accounting`, `hr-admin`, `expenses` and `purchases` are closed, so the core's comparison keeps a bank detail out of a
  server's results;
- every write has its compensation (or says there is none) and its typed errors on its `PROFILE.md` row, and
  every tool of the file is documented there, and nothing else is.

Runs in the core's environment (CI's `templates` job), like the repository's other tests.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from tranibor_core.plugins.profiles import profile_problems

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
PROFILES = ("time-billing", "accounting", "hr-admin", "crm", "expenses", "purchases")

REQUIRED_TOOLS = {
    "time-billing": {
        "get_provider", "list_people", "get_person", "list_projects", "get_project", "list_orders", "get_order",
        "list_timesheets", "get_timesheet", "list_deliveries", "list_invoices", "get_invoice", "list_absences",
        "list_expense_lines", "create_invoice_draft", "discard_invoice_draft", "validate_expense_line",
        "reject_expense_line", "reopen_expense_line",
    },
    "accounting": {
        "get_provider", "list_customer_invoices", "get_customer_invoice", "list_receipts",
        "list_unreconciled_transactions", "list_supplier_invoices", "get_supplier_invoice", "list_suppliers",
        "get_supplier",
    },
    "hr-admin": {"get_provider", "list_absences", "list_leave_balances", "list_movements", "list_pay_variables"},
    "crm": {
        "get_provider", "list_companies", "get_company", "list_contacts", "get_contact", "list_opportunities",
        "get_opportunity", "list_activities", "list_activity_types", "log_activity", "delete_activity",
    },
    # core ADR 0334: what a person's automation needs to record card payments as expense lines
    "expenses": {"get_provider", "list_expense_types", "record_card_expenses"},
    # core ADR 0334: what a person's automation needs to record each month of a business card on a yearly purchase
    "purchases": {
        "get_provider", "get_purchase_settings", "list_card_purchases", "open_card_purchase", "record_card_month",
    },
}  # fmt: skip
WRITES = {
    "time-billing": {
        "create_invoice_draft", "discard_invoice_draft", "validate_expense_line", "reject_expense_line",
        "reopen_expense_line",
    },
    "accounting": set(),
    "hr-admin": set(),
    "crm": {"log_activity", "delete_activity"},
    "expenses": {"record_card_expenses"},
    "purchases": {"open_card_purchase", "record_card_month"},
}  # fmt: skip
#: The compensation each write documents; `None` is "none", and the row must say so.
COMPENSATION = {
    "create_invoice_draft": "discard_invoice_draft",
    "discard_invoice_draft": None,
    "validate_expense_line": "reopen_expense_line",
    "reject_expense_line": "reopen_expense_line",
    "reopen_expense_line": None,
    "log_activity": "delete_activity",
    "delete_activity": None,
    "record_card_expenses": None,
    "open_card_purchase": None,
    "record_card_month": None,
}
BANK_DETAIL = re.compile(
    r"iban|bic$|^bic|swift|bank|account_number|routing|sort_code|bsb|payment_details|salary|rib$", re.I
)
PAYMENT_TOOL = re.compile(r"(^|_)(pay|payment|payments|transfer|wire|sepa|payout|disburse|remit)(_|$)", re.I)
ERROR_CODES = ("refused", "not_found", "conflict", "not_supported", "rate_limited", "backend_error")


def load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((PLUGINS / name / "profiles" / f"{name}.yaml").read_text())
    assert isinstance(loaded, dict)
    return loaded


def tools(name: str) -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in load(name)["tools"]}


def property_names(schema: Any) -> list[str]:
    """Every property name written anywhere in `schema`, `$defs` included."""
    found: list[str] = []
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                found.extend(value)
            found.extend(property_names(value))
    elif isinstance(schema, list):
        for item in schema:
            found.extend(property_names(item))
    return found


def objects(schema: Any) -> list[dict[str, Any]]:
    """Every sub-schema that declares `properties`."""
    found: list[dict[str, Any]] = []
    if isinstance(schema, dict):
        if isinstance(schema.get("properties"), dict):
            found.append(schema)
        for value in schema.values():
            found.extend(objects(value))
    elif isinstance(schema, list):
        for item in schema:
            found.extend(objects(item))
    return found


def profile_page(name: str) -> str:
    return (PLUGINS / name / "profiles" / "PROFILE.md").read_text()


def rows(name: str, heading: str) -> dict[str, str]:
    """The table rows under `## <heading>` of PROFILE.md, by the first backticked word of the row."""
    section = re.search(rf"^## {re.escape(heading)}.*?\n(.*?)(?=^## |\Z)", profile_page(name), re.S | re.M)
    assert section, f"{name}/PROFILE.md: no `## {heading}` section"
    out: dict[str, str] = {}
    for line in section.group(1).splitlines():
        match = re.match(r"^\| `([a-z_]+)`", line)
        if match:
            out[match.group(1)] = line
    return out


@pytest.mark.parametrize("name", PROFILES)
def test_the_profile_is_one_the_core_accepts(name: str) -> None:
    doc = load(name)
    assert profile_problems(doc, f"{name}.yaml") == []
    assert (doc["name"], doc["version"]) == (name, 1)
    manifest = yaml.safe_load((PLUGINS / name / "plugin.yaml").read_text())
    assert manifest["contents"]["profiles"] == [f"profiles/{name}.yaml"]


@pytest.mark.parametrize("name", PROFILES)
def test_the_profile_lists_the_tools_the_lot_asked_for_and_no_other(name: str) -> None:
    assert set(tools(name)) == REQUIRED_TOOLS[name]


@pytest.mark.parametrize("name", PROFILES)
def test_every_write_is_under_human_approval_with_the_platform_key(name: str) -> None:
    declared = tools(name)
    writes = {n for n, t in declared.items() if t["access"] == "write"}
    assert writes == WRITES[name]
    for n, tool in declared.items():
        if n in writes:
            assert tool.get("human_approval") is True, f"{name}.{n}: a write is a floor of human_approval"
            assert tool.get("platform_arguments") == ["action_key"], f"{name}.{n}: a write takes `action_key`"
        else:
            assert not tool.get("human_approval") and not tool.get("platform_arguments"), f"{name}.{n}: a read"
        assert "action_key" not in property_names(tool["input"]), f"{name}.{n}: `action_key` is not an input"


@pytest.mark.parametrize("name", PROFILES)
def test_no_tool_pays_and_no_schema_has_a_bank_detail(name: str) -> None:
    doc = load(name)
    # a read is a `get_` or a `list_` (so `list_pay_variables` is a read of pay elements, not a payment); a write
    # is one of the documented writes, none of which is named like a payment
    assert [n for n, t in tools(name).items() if t["access"] == "read" and not n.startswith(("get_", "list_"))] == []
    assert [n for n, t in tools(name).items() if t["access"] == "write" and PAYMENT_TOOL.search(n)] == []
    named = sorted({p for p in property_names(doc) if BANK_DETAIL.search(p)})
    assert named == [], f"{name}: properties named like a bank detail or a salary: {named}"


@pytest.mark.parametrize("name", ["accounting", "hr-admin", "crm", "expenses", "purchases"])
def test_the_shapes_of_the_sensitive_profiles_are_closed(name: str) -> None:
    for schema in objects(load(name)):
        assert schema.get("additionalProperties") is False, f"{name}: an open object with {list(schema['properties'])}"


@pytest.mark.parametrize("name", PROFILES)
def test_every_list_is_paged_the_same_way(name: str) -> None:
    for n, tool in tools(name).items():
        if not n.startswith("list_"):
            continue
        properties = tool["input"]["properties"]
        assert properties["limit"]["maximum"] == 100 and properties["limit"]["minimum"] == 1, f"{name}.{n}"
        assert "cursor" in properties, f"{name}.{n}"
        assert {"total", "next_cursor"} <= set(tool["output"]["required"]), f"{name}.{n}"


@pytest.mark.parametrize("name", PROFILES)
def test_profile_page_documents_every_tool_and_only_them(name: str) -> None:
    declared = tools(name)
    documented = set(rows(name, "Reads"))
    if WRITES[name]:
        documented |= set(rows(name, "Writes"))
    assert documented == set(declared)
    for n, line in rows(name, "Reads").items():
        assert declared[n]["access"] == "read", f"{name}.{n} is documented as a read"
        # A get that looks a record up by an argument says what happens when there is none; one without an argument
        # (`get_provider`, a settings read) looks nothing up.
        looks_up = n.startswith("get_") and bool(declared[n]["input"].get("required"))
        assert "`not_found`" in line or not looks_up, f"{name}.{n}: no `not_found`"
    for n in rows(name, "Reads"):
        if n.startswith("list_"):
            assert "`refused`" in rows(name, "Reads")[n], f"{name}.{n}: no `refused`"


@pytest.mark.parametrize("name", ["time-billing", "crm", "expenses", "purchases"])
def test_every_write_row_has_its_compensation_idempotence_and_errors(name: str) -> None:
    for n, line in rows(name, "Writes").items():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == 6, (
            f"{name}.{n}: a write row has operation, arguments, result, compensation, idempotence, errors"
        )
        _, arguments, _, compensation, idempotence, errors = cells
        assert "`action_key`" in idempotence, f"{name}.{n}: the idempotence key"
        assert re.search(r"`(refused|not_found|conflict)", errors), f"{name}.{n}: its typed errors"
        assert "action_key" not in arguments
        expected = COMPENSATION[n]
        if expected is None:
            assert compensation.startswith("none"), f"{name}.{n}: says why it has no compensation"
        else:
            assert f"`{expected}`" in compensation, f"{name}.{n}: compensation is {expected}"
            assert expected in tools(name) and tools(name)[expected]["access"] == "write"


@pytest.mark.parametrize("name", PROFILES)
def test_profile_page_names_the_typed_errors_and_the_bank_rule(name: str) -> None:
    page = profile_page(name)
    for code in ERROR_CODES:
        if code == "conflict" and not WRITES[name]:
            continue
        assert f"`{code}`" in page, f"{name}/PROFILE.md: the error `{code}`"
    assert "No bank detail" in page or "no bank detail" in page


def test_the_compensations_read_what_the_writes_return() -> None:
    declared = {**tools("time-billing"), **tools("crm")}
    for write, target in COMPENSATION.items():
        if target is None:
            continue
        id_field = next(iter(declared[target]["input"]["required"]))
        assert (
            id_field in declared[write]["output"]["required"] or id_field in declared[write]["output"]["properties"]
        ), f"{write} does not return `{id_field}`, so {target} cannot be rendered from its result"
