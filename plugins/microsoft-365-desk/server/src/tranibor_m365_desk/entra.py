# SPDX-License-Identifier: Apache-2.0
"""What the desk needs at Microsoft, and the automated check of its Entra application.

The desk reaches ONE mailbox with the application's own credentials. Its mail rights are **Exchange RBAC for
Applications roles**, assigned on a management scope that holds that mailbox only, never Microsoft Graph
application permissions granted in Entra (those are tenant-wide and add to the scoped roles: every mailbox
would be reachable). So the Entra application asks for NO permission at all, and `EXCHANGE_ROLES` is the whole
list of what an Exchange administrator assigns, per mailbox:

- `Application Mail.ReadWrite`: read the mailbox's messages and their attachments' names, categorise them,
  keep the platform's status, and make the drafts of a reply and of a forward;
- `Application Mail.Send`: send those drafts.

A finance mailbox (`forward`, `classify_attachments`, the fraud rule) needs nothing more than an IT desk: the
forward is a draft (`createForward`, ReadWrite) then a send (Mail.Send). The fake tenant enforces exactly these
two roles (`FakeMicrosoft.roles`), and `tests/test_entra.py` plays every tool on a tenant that granted these two
and no other.

Usage::

    python -m tranibor_m365_desk.entra check app.json        # the application as Entra holds it
    python -m tranibor_m365_desk.entra rbac --client-id <id> --object-id <id> adv-fr@boreal-conseil.example

`check` prints each problem and exits 1, or prints `ok`; `rbac` prints the Exchange Online PowerShell that assigns
`EXCHANGE_ROLES` on one scope per mailbox.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

#: The roles an Exchange administrator assigns the application, on a scope of the desk's mailbox only.
ROLE_READ_WRITE = "Application Mail.ReadWrite"
ROLE_SEND = "Application Mail.Send"
EXCHANGE_ROLES = (ROLE_READ_WRITE, ROLE_SEND)

_MAILBOX = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,63}$")
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def problems(app: dict[str, Any]) -> list[str]:
    """What breaks the desk's rules; empty when the application is exactly what the desk needs."""
    found: list[str] = []
    if app.get("signInAudience") != "AzureADMyOrg":
        found.append(f"signInAudience is {app.get('signInAudience')!r}: single tenant (AzureADMyOrg) expected")
    for resource in app.get("requiredResourceAccess") or []:
        for access in resource.get("resourceAccess") or []:
            kind = "an application permission" if access.get("type") == "Role" else "a delegated permission"
            found.append(
                f"{access.get('id')}: {kind} on {resource.get('resourceAppId')}: none expected, the mail rights are "
                "Exchange RBAC for Applications roles on the mailbox's scope (an Entra grant reaches every mailbox)"
            )
    web = app.get("web") or {}
    if web.get("redirectUris"):
        found.append("web redirect URIs: none expected, the desk signs nobody in")
    for platform in ("spa", "publicClient"):
        if (app.get(platform) or {}).get("redirectUris"):
            found.append(f"{platform} redirect URIs: none expected")
    implicit = web.get("implicitGrantSettings") or {}
    if implicit.get("enableAccessTokenIssuance") or implicit.get("enableIdTokenIssuance"):
        found.append("implicit grant is on: off expected")
    if app.get("isFallbackPublicClient"):
        found.append("public client flows are allowed: off expected")
    return found


def rbac_script(client_id: str, object_id: str, mailboxes: list[str]) -> str:
    """The Exchange Online PowerShell that registers the application and assigns `EXCHANGE_ROLES` on one
    management scope per mailbox. Refuses what is not a GUID or a mailbox address (it is pasted in a shell)."""
    for guid in (client_id, object_id):
        if not _GUID.match(guid):
            raise ValueError(f"{guid!r} is not a GUID")
    if not mailboxes or any(not _MAILBOX.match(m) for m in mailboxes):
        raise ValueError("give at least one mailbox address, each a plain address")
    lines = [
        "Connect-ExchangeOnline",
        f'New-ServicePrincipal -AppId {client_id} -ObjectId {object_id} -DisplayName "Tranibor desk"',
    ]
    for mailbox in mailboxes:
        scope = f"Tranibor desk {mailbox}"
        lines.append(
            f'New-ManagementScope -Name "{scope}" -RecipientRestrictionFilter "PrimarySmtpAddress -eq \'{mailbox}\'"'
        )
        lines += [
            f'New-ManagementRoleAssignment -App {client_id} -Role "{role}" -CustomResourceScope "{scope}"'
            for role in EXCHANGE_ROLES
        ]
        lines.append(f"Test-ServicePrincipalAuthorization -Identity {client_id} -Resource {mailbox}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The Entra application and the Exchange RBAC of the desk.")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check the application as Entra holds it")
    check.add_argument("app", type=Path, help="the application as JSON (az ad app show, or the portal's manifest)")
    rbac = commands.add_parser("rbac", help="print the Exchange PowerShell that scopes the roles to mailboxes")
    rbac.add_argument("--client-id", required=True)
    rbac.add_argument("--object-id", required=True, help="the Enterprise application's object id")
    rbac.add_argument("mailbox", nargs="+")
    arguments = parser.parse_args(argv)
    if arguments.command == "rbac":
        try:
            print(rbac_script(arguments.client_id, arguments.object_id, arguments.mailbox))
        except ValueError as refused:
            print(refused, file=sys.stderr)
            return 2
        return 0
    found = problems(json.loads(arguments.app.read_text(encoding="utf-8")))
    for problem in found:
        print(problem)
    if not found:
        print("ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
