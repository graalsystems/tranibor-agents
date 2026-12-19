# SPDX-License-Identifier: Apache-2.0
"""`servers/pennylane.yaml` is what the platform governs, `accounting.yaml` is the contract: the three agree.

The two reads of this provider's own (`list_card_expenses`, `get_card_expense_receipt`) are in no profile: their
contract is the descriptor's closed shapes, checked here the same way.

The core's `tranibor plugin validate` proves the descriptor keeps the profile (CI's `plugins` job). These tests prove
what it cannot: that the server really serves those tools, with those arguments, and that what it returns is inside
the profile's closed shapes, on every tool and on data that carries bank details.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

from .conftest import PLUGIN, PROFILE, Mcp

DESCRIPTOR = yaml.safe_load((PLUGIN / "servers" / "pennylane.yaml").read_text())
TOOLS = {t["name"]: t for t in PROFILE["tools"]}
OPERATIONS = {op["name"]: op for op in DESCRIPTOR["operations"]}
#: This provider's own reads, after the profile's, with the descriptor's shapes as their contract.
OWN = ("list_card_expenses", "get_card_expense_receipt")


def validator(tool: str) -> Draft202012Validator:
    if tool in OWN:
        return Draft202012Validator(OPERATIONS[tool]["output_schema"], format_checker=FormatChecker())
    schema = dict(TOOLS[tool]["output"])
    schema["$defs"] = PROFILE["$defs"]
    return Draft202012Validator(schema, format_checker=FormatChecker())


def inputs(tool: str) -> set[str]:
    if tool in OWN:
        return set(OPERATIONS[tool]["input_schema"]["properties"])
    return set(TOOLS[tool]["input"]["properties"])


#: One call per tool, with what makes its answer rich: every field the profile lists is served somewhere.
CALLS: list[tuple[str, dict[str, Any]]] = [
    ("get_provider", {}),
    ("list_customer_invoices", {}),
    ("list_customer_invoices", {"state": "draft"}),
    ("get_customer_invoice", {"invoice_id": "3"}),
    ("list_receipts", {}),
    ("list_unreconciled_transactions", {}),
    ("list_supplier_invoices", {}),
    ("get_supplier_invoice", {"invoice_id": "1"}),
    ("list_suppliers", {"include_archived": True}),
    ("get_supplier", {"supplier_id": "3"}),
    ("list_card_expenses", {}),
    ("get_card_expense_receipt", {"expense_id": "10"}),
]


def test_the_server_serves_the_profiles_tools_its_own_two_and_no_other(mcp: Mcp) -> None:
    served = {t["name"] for t in mcp.tools()}
    assert served == set(TOOLS) | set(OWN) == set(OPERATIONS)
    assert not set(OWN) & set(TOOLS)
    assert [op["name"] for op in DESCRIPTOR["operations"]][-2:] == list(OWN)


def test_every_operation_is_a_read_without_approval_compensation_or_platform_argument() -> None:
    for op in DESCRIPTOR["operations"]:
        assert op["access"] == "read", op["name"]
        assert not {"human_approval", "compensation", "platform_arguments"} & set(op), op["name"]


def test_the_descriptor_says_it_implements_the_profile_and_reaches_one_host() -> None:
    assert DESCRIPTOR["implements"] == ["accounting/accounting@1"]
    assert DESCRIPTOR["egress"] == {"hosts": ["app.pennylane.com"]}
    assert DESCRIPTOR["secret_fields"] == ["api_token"]
    assert DESCRIPTOR["fake"]["env"] == {"PENNYLANE_FAKE": "1"}


def test_a_tool_takes_every_argument_the_profile_gives_it(mcp: Mcp) -> None:
    for tool in mcp.tools():
        assert inputs(tool["name"]) == set(tool["inputSchema"]["properties"]), tool["name"]


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=lambda v: v if isinstance(v, str) else "")
def test_every_answer_is_inside_the_profiles_closed_shape(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    answer = mcp.call(tool, **arguments)
    problems = [e.message for e in validator(tool).iter_errors(answer)]
    assert not problems, problems


def test_the_profile_shape_would_catch_a_bank_field_in_an_answer(mcp: Mcp) -> None:
    """The guard of the guard: were a server to add `iban` to a supplier, the profile's own schema refuses it."""
    answer = mcp.call("get_supplier", supplier_id="1")
    answer["supplier"]["iban"] = "FR7630006000011234567890189"
    assert [e.message for e in validator("get_supplier").iter_errors(answer)]


def test_the_fake_does_carry_bank_details_so_the_checks_above_mean_something(mcp: Mcp) -> None:
    assert "iban" in json.dumps(mcp.fake.data["suppliers"]) and "billing_iban" in json.dumps(mcp.fake.data["customers"])
    assert "FR76 3000 6000" in json.dumps(mcp.fake.data["transactions"])
