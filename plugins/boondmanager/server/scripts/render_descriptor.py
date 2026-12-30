# SPDX-License-Identifier: Apache-2.0
"""Write the `operations` of `servers/boondmanager.yaml`.

The descriptor must serve every tool of the five profiles with the same access, a governance never weaker and schemas
the core's validator can compare with the profile's (`input_schema` and `output_schema`, `$defs` at their root,
core ADR 0224). They are the profile's own, so they are generated, never typed. A generic record tool belongs to no
profile: its description and its input schema are the live tool's own, and what the platform governs (access, approval,
effects, timeout) is the table below. `tests/test_descriptor.py` and `tests/records/test_records_descriptor.py` fail on
any difference:

    uv run python scripts/render_descriptor.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import yaml
from mcp import Client

from tranibor_boondmanager.app import Runtime, build_server
from tranibor_boondmanager.config import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from profile_schema import descriptor_schema, served_tool, served_tools

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "boondmanager.yaml"
COMPENSATIONS = {
    "create_invoice_draft": (
        "discard_invoice_draft",
        {"invoice_id": "{{ result.invoice_id }}", "reason": "Creation undone."},
    ),
    "validate_expense_line": (
        "reopen_expense_line",
        {"expense_line_id": "{{ result.expense_line_id }}", "reason": "Validation undone."},
    ),
    "reject_expense_line": (
        "reopen_expense_line",
        {"expense_line_id": "{{ result.expense_line_id }}", "reason": "Rejection undone."},
    ),
    "log_activity": (
        "delete_activity",
        {"activity_id": "{{ result.activity_id }}", "reason": "Logging undone."},
    ),
}


class NoAliases(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True


#: Seconds: a batch reads, then writes, each of up to a hundred records.
LONG = 120

GOVERNANCE: dict[str, dict[str, Any]] = {
    "describe_record_types": {"access": "read"},
    "get_dictionary": {"access": "read"},
    "search_records": {"access": "read"},
    "get_record": {"access": "read"},
    "get_record_rights": {"access": "read"},
    "get_my_account": {"access": "read"},
    "run_report": {"access": "read", "timeout_s": LONG},
    "read_document": {"access": "read", "timeout_s": 60},
    "create_record_preview": {"access": "read", "timeout_s": LONG},
    "update_records_preview": {"access": "read", "timeout_s": LONG},
    "delete_record_preview": {"access": "read"},
    "bulk_create_records_preview": {"access": "read", "timeout_s": LONG},
    "bulk_update_records_preview": {"access": "read", "timeout_s": LONG},
    "bulk_delete_records_preview": {"access": "read", "timeout_s": LONG},
    "decide_reports_preview": {"access": "read", "timeout_s": LONG},
    "set_flag_preview": {"access": "read", "timeout_s": LONG},
    "attach_document_preview": {"access": "read", "timeout_s": 60},
    "delete_document_preview": {"access": "read"},
    # No action_key: a creation without an answer is searched for, never sent again.
    "create_record": {"access": "write", "human_approval": True, "timeout_s": LONG},
    # Sent again, a change already made is `unchanged`: the platform may resend a confirmed one.
    "update_records": {
        "access": "write",
        "human_approval": True,
        "platform_arguments": ["action_key"],
        "timeout_s": LONG,
    },
    "delete_record": {"access": "write", "human_approval": True, "effects": ["destructive"]},
    "bulk_create_records": {"access": "write", "human_approval": True, "timeout_s": LONG},
    "bulk_update_records": {
        "access": "write",
        "human_approval": True,
        "platform_arguments": ["action_key"],
        "timeout_s": LONG,
    },
    # Sent again, a record already deleted is `already_gone`.
    "bulk_delete_records": {
        "access": "write",
        "human_approval": True,
        "effects": ["destructive"],
        "platform_arguments": ["action_key"],
        "timeout_s": LONG,
    },
    # BoondManager tells the employee; a report already decided so is left alone, so it may be sent again.
    "decide_reports": {
        "access": "write",
        "human_approval": True,
        "effects": ["external"],
        "platform_arguments": ["action_key"],
        "timeout_s": LONG,
    },
    "set_flag": {
        "access": "write",
        "human_approval": True,
        "platform_arguments": ["action_key"],
        "timeout_s": LONG,
    },
    "attach_document": {"access": "write", "human_approval": True, "timeout_s": 60},
    "delete_document": {"access": "write", "human_approval": True, "effects": ["destructive"]},
}


def profile_operations() -> list[dict[str, Any]]:
    """The operations of the five profiles, as the profiles word them."""
    out: list[dict[str, Any]] = []
    for name in served_tools():
        tool, _ = served_tool(name)
        op: dict[str, Any] = {"name": tool["name"], "access": tool["access"]}
        if tool["access"] == "write":
            op["human_approval"] = True
            op["platform_arguments"] = ["action_key"]
            if tool["name"] in COMPENSATIONS:
                operation, arguments = COMPENSATIONS[tool["name"]]
                op["compensation"] = {"operation": operation, "arguments": arguments}
        op["description"] = tool["description"]
        op["input_schema"] = descriptor_schema(tool["name"], "input")
        op["output_schema"] = descriptor_schema(tool["name"], "output")
        out.append(op)
    return out


def _bare(schema: Any) -> Any:
    """The schema without the titles pydantic derives from the names."""
    if isinstance(schema, dict):
        return {
            key: ({name: _bare(item) for name, item in value.items()} if key == "properties" else _bare(value))
            for key, value in schema.items()
            if not (key == "title" and isinstance(value, str))
        }
    return [_bare(item) for item in schema] if isinstance(schema, list) else schema


def _input_schema(tool: Any, platform: list[str]) -> dict[str, Any]:
    schema: dict[str, Any] = _bare(tool.input_schema)
    schema["properties"] = {k: v for k, v in schema.get("properties", {}).items() if k not in platform}
    return {**schema, "additionalProperties": False}


async def record_operations() -> list[dict[str, Any]]:
    """The generic operations, as the live tools word them."""
    server = build_server(Runtime(Settings.from_env({"BOOND_FAKE": "1"})))
    async with Client(server) as client:
        served = {tool.name: tool for tool in (await client.list_tools()).tools}
    generic = set(served) - set(served_tools())
    if generic != set(GOVERNANCE):
        raise SystemExit(f"not governed or not served: {sorted(generic ^ set(GOVERNANCE))}")
    return [
        {
            "name": name,
            **governed,
            "description": " ".join((served[name].description or "").split()),
            "input_schema": _input_schema(served[name], governed.get("platform_arguments", [])),
        }
        for name, governed in GOVERNANCE.items()
    ]


async def operations() -> list[dict[str, Any]]:
    return [*profile_operations(), *await record_operations()]


def render(text: str, listed: list[dict[str, Any]]) -> str:
    head, mark, _ = text.partition("\noperations:\n")
    if not mark:
        raise SystemExit(f"{DESCRIPTOR} has no `operations:` line")
    return head + "\n" + yaml.dump({"operations": listed}, Dumper=NoAliases, sort_keys=False, width=110)


if __name__ == "__main__":
    DESCRIPTOR.write_text(render(DESCRIPTOR.read_text(), asyncio.run(operations())))
