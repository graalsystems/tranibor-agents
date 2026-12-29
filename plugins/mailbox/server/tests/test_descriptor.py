# SPDX-License-Identifier: Apache-2.0
"""`servers/mailbox.yaml` and the server agree, and the descriptor says what ADR 0395 asks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from mcp import Client
from mcp.server.mcpserver import MCPServer

from tranibor_mailbox.app import Runtime, build_server
from tranibor_mailbox.config import Settings

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = ROOT / "servers" / "mailbox.yaml"
PROCEDURE = ROOT / "procedures" / "connector.mcp.mailbox.md"
READS = {"list_messages", "read_message", "read_attachment"}
WRITES = {"send_message", "move_message"}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def server() -> MCPServer:
    return build_server(Runtime(Settings.from_env({"MAILBOX_FAKE": "1"})))


async def test_what_is_served_is_what_is_declared() -> None:
    declared = {op["name"]: op for op in descriptor()["operations"]}
    async with Client(server()) as client:
        served = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
    assert set(served) == set(declared) == READS | WRITES
    for name, schema in served.items():
        written = declared[name]["input_schema"]
        assert set(schema["properties"]) == set(written["properties"]), name
        required = set(schema.get("required", []))
        assert required == set(written.get("required", [])), name
    # The platform's first listing replaces the declared schema with the served one: the file argument must
    # be typed there exactly so, or no file can be given. And `action_key` is filled after the check.
    attachment = served["send_message"]["properties"]["attachment"]
    assert (attachment["type"], attachment["format"]) == ("object", "artifact")
    assert "anyOf" not in attachment
    assert "action_key" not in served["send_message"].get("required", [])


def test_the_operations() -> None:
    d = descriptor()
    operations = {op["name"]: op for op in d["operations"]}
    assert {n for n, op in operations.items() if op["access"] == "read"} == READS
    assert d["messages"] == {"list": "list_messages", "read": "read_message", "attachment": "read_attachment"}
    for name in WRITES:
        # `approval` by the default of a write, and no floor: a partner may set `after_person`.
        assert operations[name]["access"] == "write" and "human_approval" not in operations[name], name
    assert operations["send_message"]["platform_arguments"] == ["action_key"]
    assert "external" in operations["send_message"]["effects"]


def test_the_connector() -> None:
    d = descriptor()
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/mailbox-mcp@sha256:0{64}", d["image"])
    properties = d["config_schema"]["properties"]
    assert set(properties) == {"address", "imap", "smtp", "folder", "sent_folder", "password"}
    assert d["secret_fields"] == ["password"]
    assert d["egress"] == {"mail_fields": ["imap", "smtp"]}
    assert all(p.get("x-help") and p.get("x-link") and p.get("title") for p in properties.values())
    env = {p["x-env"]: name for name, p in properties.items()}
    read = Settings.from_env(
        {
            "MAILBOX_ADDRESS": "office@example.com",
            "MAILBOX_IMAP": "imaps://imap.example.com",
            "MAILBOX_SMTP": "smtp://smtp.example.com:587",
            "MAILBOX_PASSWORD": "p",
            "MAILBOX_FOLDER": "Requests",
            "MAILBOX_SENT_FOLDER": "Sent Items",
        }
    )
    assert set(env) == {f"MAILBOX_{name.upper()}" for name in properties}
    assert (read.folder, read.sent_folder, read.smtp.port if read.smtp else 0) == ("Requests", "Sent Items", 587)


def test_the_form_accepts_what_the_server_accepts() -> None:
    properties = descriptor()["config_schema"]["properties"]
    for value in ("imaps://imap.example.com", "imaps://imap.example.com:993"):
        assert re.fullmatch(properties["imap"]["pattern"], value)
    for value in ("smtps://smtp.example.com", "smtp://smtp.example.com:587"):
        assert re.fullmatch(properties["smtp"]["pattern"], value)
    for value in ("smtp://smtp.example.com", "smtp://smtp.example.com:25", "imaps://a:b@h.example.com"):
        assert not re.fullmatch(properties["smtp"]["pattern"], value)
        assert not re.fullmatch(properties["imap"]["pattern"], value)


def test_the_procedure_describes_the_fields() -> None:
    front = yaml.safe_load(PROCEDURE.read_text().split("---")[1])
    assert set(front["fields"]) == set(descriptor()["config_schema"]["properties"])


def test_the_declared_fake_needs_nothing_of_the_configuration() -> None:
    d = descriptor()
    assert d["fake"] == {"env": {"MAILBOX_FAKE": "1"}, "scenes": ["default"]}
    assert not set(d["fake"]["env"]) & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    assert Settings.from_env({**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "t"}).fake
