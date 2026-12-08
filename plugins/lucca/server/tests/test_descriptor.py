# SPDX-License-Identifier: Apache-2.0
"""`servers/lucca.yaml` is what the platform governs, `hr-admin.yaml` is the contract: the three agree.

The core's `tranibor plugin validate` proves the descriptor keeps the profile (CI's `plugins` job). These tests prove
what it cannot: that the server really serves those tools, with those arguments, and that what it returns is inside
the profile's closed shapes, on every tool and on data that carries bank, pay and medical details.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

from tranibor_lucca.fake import IBAN_IN_A_LABEL, MEDICAL_WORD

from .conftest import PLUGIN, PROFILE, Mcp

DESCRIPTOR = yaml.safe_load((PLUGIN / "servers" / "lucca.yaml").read_text())
TOOLS = {t["name"]: t for t in PROFILE["tools"]}


def validator(tool: str) -> Draft202012Validator:
    schema = dict(TOOLS[tool]["output"])
    schema["$defs"] = PROFILE["$defs"]
    return Draft202012Validator(schema, format_checker=FormatChecker())


#: One call per served tool, with what makes its answer rich.
CALLS: list[tuple[str, dict[str, Any]]] = [
    ("get_provider", {}),
    ("list_absences", {"from": "2026-11-01", "to": "2026-11-30"}),
    ("list_absences", {"from": "2026-12-21", "to": "2026-12-22", "email": "Camille.Durand@boreal.example"}),
    ("list_absences", {"from": "2026-11-01", "to": "2026-11-30", "state": "cancelled"}),
    ("list_movements", {}),
    ("list_pay_variables", {"period": "2026-11"}),
    ("list_pay_variables", {"period": "2026-10"}),
]


def test_the_server_serves_the_profiles_tools_and_no_other(mcp: Mcp) -> None:
    served = {t["name"] for t in mcp.tools()}
    assert served == set(TOOLS) == {op["name"] for op in DESCRIPTOR["operations"]}


def test_every_operation_is_a_read_without_approval_compensation_or_platform_argument() -> None:
    for op in DESCRIPTOR["operations"]:
        assert op["access"] == "read", op["name"]
        assert not {"human_approval", "compensation", "platform_arguments"} & set(op), op["name"]


def test_the_descriptor_says_it_implements_the_profile_and_reaches_the_accounts_host_only() -> None:
    assert DESCRIPTOR["implements"] == ["hr-admin/hr-admin@1"]
    assert DESCRIPTOR["egress"] == {"from_fields": ["base_url"]}
    assert DESCRIPTOR["secret_fields"] == ["api_key"]
    assert DESCRIPTOR["fake"]["env"] == {"LUCCA_FAKE": "1"}
    properties = DESCRIPTOR["config_schema"]["properties"]
    assert {"base_url", "api_key", "instance", "leave_kinds", "pay_kinds"} == set(properties)


def test_a_tool_takes_every_argument_the_profile_gives_it(mcp: Mcp) -> None:
    for tool in mcp.tools():
        wanted = set(TOOLS[tool["name"]]["input"]["properties"])
        assert wanted == set(tool["inputSchema"]["properties"]), tool["name"]
        assert set(TOOLS[tool["name"]]["input"].get("required", [])) == set(tool["inputSchema"].get("required", []))


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=lambda v: v if isinstance(v, str) else "")
def test_every_answer_is_inside_the_profiles_closed_shape(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    answer = mcp.call(tool, **arguments)
    problems = [e.message for e in validator(tool).iter_errors(answer)]
    assert not problems, problems


def test_the_profile_shape_would_catch_a_private_field_in_an_answer(mcp: Mcp) -> None:
    """The guard of the guard: were a server to add an `iban` or a salary to a person, the profile's schema refuses."""
    answer = mcp.call("list_movements")
    assert not list(validator("list_movements").iter_errors(answer))
    answer["movements"][0]["person"]["iban"] = "FR7630006000011234567890189"
    assert [e.message for e in validator("list_movements").iter_errors(answer)]


def test_the_fake_does_carry_private_details_so_the_checks_above_mean_something(mcp: Mcp) -> None:
    users = json.dumps(mcp.fake.data["users"])
    assert "iban" in users and "insuranceNumber" in users and "theoreticalRemuneration" in users
    leaves = json.dumps(mcp.fake.data["leaves"])
    assert MEDICAL_WORD in leaves and IBAN_IN_A_LABEL in leaves
