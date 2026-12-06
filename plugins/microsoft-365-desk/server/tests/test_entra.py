# SPDX-License-Identifier: Apache-2.0
"""What the desk needs at Microsoft: no Entra permission, two Exchange roles on the mailbox's scope."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from tranibor_m365_desk.entra import EXCHANGE_ROLES, main, problems, rbac_script
from tranibor_m365_desk.fake import FakeMicrosoft

from .conftest import Mcp, finance_mcp
from .test_finance import FRAUDS, INVOICE, forward_args

SERVER = Path(__file__).resolve().parents[1]
PLUGIN = SERVER.parent
APP = json.loads((SERVER / "entra" / "desk.json").read_text())
CLIENT, OBJECT = "0f6f2f1c-1111-4222-8333-444455556667", "0f6f2f1c-1111-4222-8333-444455556668"


def test_the_shipped_application_asks_for_nothing_at_all() -> None:
    assert problems(APP) == []
    assert APP["requiredResourceAccess"] == []


def test_a_graph_permission_in_entra_is_refused_whatever_its_kind() -> None:
    """An Entra grant is tenant-wide and adds to the scoped roles: every mailbox would be reachable."""
    mail_readwrite = "e2a3a72e-5f79-4c64-b1b1-878b674786c9"  # gitleaks:allow - a public permission id
    for kind in ("Role", "Scope"):
        app = copy.deepcopy(APP)
        app["requiredResourceAccess"] = [
            {
                "resourceAppId": "00000003-0000-0000-c000-000000000000",
                "resourceAccess": [{"id": mail_readwrite, "type": kind}],
            }
        ]
        (found,) = problems(app)
        assert mail_readwrite in found and "Exchange RBAC" in found


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"signInAudience": "AzureADMultipleOrgs"}, "single tenant"),
        ({"web": {"redirectUris": ["https://x.example/cb"]}}, "redirect URIs"),
        ({"spa": {"redirectUris": ["https://x.example/cb"]}}, "spa redirect"),
        ({"web": {"implicitGrantSettings": {"enableIdTokenIssuance": True}}}, "implicit grant"),
        ({"isFallbackPublicClient": True}, "public client"),
    ],
)
def test_the_rest_of_the_application_is_pinned(change: dict[str, Any], expected: str) -> None:
    (found,) = problems({**APP, **change})
    assert expected in found


def test_the_command_checks_and_prints_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(SERVER / "entra" / "desk.json")]) == 0
    assert capsys.readouterr().out.strip() == "ok"
    broken = tmp_path / "app.json"
    broken.write_text(json.dumps({**APP, "signInAudience": "AzureADandPersonalMicrosoftAccount"}))
    assert main(["check", str(broken)]) == 1


def test_the_exchange_roles_are_exactly_these_two() -> None:
    assert EXCHANGE_ROLES == ("Application Mail.ReadWrite", "Application Mail.Send")


def test_the_rbac_script_scopes_both_roles_to_each_mailbox_and_nothing_else() -> None:
    script = rbac_script(CLIENT, OBJECT, ["adv-fr@boreal-conseil.example", "adv-be@boreal-conseil.example"])
    assignments = re.findall(r'-Role "([^"]+)" -CustomResourceScope "([^"]+)"', script)
    assert assignments == [
        (role, f"Tranibor desk {box}")
        for box in ("adv-fr@boreal-conseil.example", "adv-be@boreal-conseil.example")
        for role in EXCHANGE_ROLES
    ]
    assert script.count("New-ManagementScope") == 2 and script.count("New-ServicePrincipal") == 1
    assert "PrimarySmtpAddress -eq 'adv-be@boreal-conseil.example'" in script


@pytest.mark.parametrize("mailbox", ["adv@x.example'; Remove-Mailbox x; '", "not an address", ""])
def test_the_rbac_script_pastes_nothing_that_is_not_an_address_or_a_guid(mailbox: str) -> None:
    with pytest.raises(ValueError, match="mailbox"):
        rbac_script(CLIENT, OBJECT, [mailbox])
    with pytest.raises(ValueError, match="GUID"):
        rbac_script("x; y", OBJECT, ["adv@x.example"])


def test_the_procedure_and_the_readme_name_exactly_these_roles() -> None:
    """A role the code needs and the procedure forgets would be a desk that fails at the first mail."""
    for page in (PLUGIN / "procedures" / "connector.mcp.microsoft-365-desk.md", PLUGIN / "README.md"):
        text = page.read_text()
        found = set(re.findall(r"Application Mail\.[A-Za-z]+", text))
        assert found == set(EXCHANGE_ROLES), (page.name, found)


# ─────────────────────────── the tenant that granted exactly those roles ───────────────────────────


async def test_every_tool_runs_on_a_tenant_that_granted_exactly_the_two_roles(finance_fake: FakeMicrosoft) -> None:
    assert finance_fake.roles == set(EXCHANGE_ROLES)
    mcp: Mcp = finance_mcp(finance_fake)
    key = INVOICE
    await mcp.call("tracker_list_candidates")
    await mcp.call("tracker_fetch_item", key=key)
    await mcp.call("classify_attachments", key=key)
    await mcp.call("reply", key=key, text="Received.", action_key="r-1", work_item_key=key)
    await mcp.call("forward", **forward_args(key))
    await mcp.call("flag_fraud_risk", key=FRAUDS[0])
    await mcp.call("tracker_set_state", key=key, status="Done")
    await mcp.call("tracker_upsert_status", key=key, markdown="status", marker="tranibor:status")
    await mcp.call("tracker_close", key=key)


@pytest.mark.parametrize("missing", EXCHANGE_ROLES)
async def test_without_one_of_them_the_desk_cannot_work_so_none_is_optional(
    missing: str, finance_fake: FakeMicrosoft
) -> None:
    finance_fake.roles.discard(missing)
    mcp = finance_mcp(finance_fake)
    needs_send = missing.endswith("Send")
    text = (
        await mcp.error("forward", **forward_args(INVOICE))
        if needs_send
        else await mcp.error("tracker_fetch_item", key=INVOICE)
    )
    assert "forbidden: " in text
