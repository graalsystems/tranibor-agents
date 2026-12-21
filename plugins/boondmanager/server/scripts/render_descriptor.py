# SPDX-License-Identifier: Apache-2.0
"""Print the `operations` of `servers/boondmanager.yaml` from the time-billing, hr-admin, crm, expenses and purchases
profiles.

The descriptor must serve every tool of the five profiles with the same access, a governance never weaker and schemas
the core's validator can compare with the profile's (`input_schema` and `output_schema`, `$defs` at their root,
core ADR 0224). They are the profile's own, so they are generated, never typed: run this when the profile moves
and paste the result (`tests/test_descriptor.py` fails on any difference).

    uv run python scripts/render_descriptor.py > /tmp/operations.yaml
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from profile_schema import descriptor_schema, served_tool, served_tools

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


def operations() -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for name in served_tools():
        tool, _ = served_tool(name)
        op: dict[str, object] = {"name": tool["name"], "access": tool["access"]}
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


if __name__ == "__main__":
    sys.stdout.write(yaml.dump({"operations": operations()}, Dumper=NoAliases, sort_keys=False, width=110))
