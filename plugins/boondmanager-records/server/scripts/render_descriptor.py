# SPDX-License-Identifier: Apache-2.0
"""Write the `operations` of `servers/boondmanager-records.yaml` from the tools the server serves.

A description and an input schema are the live tool's own, so they are generated, never typed. What the platform
governs (access, approval, effects, timeout) is the table below. `tests/test_descriptor.py` fails on any difference:

    uv run python scripts/render_descriptor.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import yaml
from mcp import Client

from tranibor_boondmanager_records.app import Runtime, build_server
from tranibor_boondmanager_records.config import Settings

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "boondmanager-records.yaml"
#: Seconds: a batch reads, then writes, each of up to fifty records.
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


class NoAliases(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True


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


async def operations() -> list[dict[str, Any]]:
    server = build_server(Runtime(Settings.from_env({"BOOND_FAKE": "1"})))
    async with Client(server) as client:
        served = {tool.name: tool for tool in (await client.list_tools()).tools}
    if set(served) != set(GOVERNANCE):
        raise SystemExit(f"not governed or not served: {sorted(set(served) ^ set(GOVERNANCE))}")
    return [
        {
            "name": name,
            **governed,
            "description": " ".join((served[name].description or "").split()),
            "input_schema": _input_schema(served[name], governed.get("platform_arguments", [])),
        }
        for name, governed in GOVERNANCE.items()
    ]


def render(text: str, listed: list[dict[str, Any]]) -> str:
    head, mark, _ = text.partition("\noperations:\n")
    if not mark:
        raise SystemExit(f"{DESCRIPTOR} has no `operations:` line")
    return head + "\n" + yaml.dump({"operations": listed}, Dumper=NoAliases, sort_keys=False, width=110)


if __name__ == "__main__":
    DESCRIPTOR.write_text(render(DESCRIPTOR.read_text(), asyncio.run(operations())))
