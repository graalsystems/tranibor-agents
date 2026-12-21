# SPDX-License-Identifier: Apache-2.0
"""The automated check of the Entra application: exactly the stage's delegated permissions."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from tranibor_microsoft_365.entra import GRAPH_APP_ID, SCOPES, STAGES, main, problems

ENTRA = Path(__file__).resolve().parents[1] / "entra"


def app(stage: int) -> dict[str, Any]:
    loaded = json.loads((ENTRA / f"stage-{stage}.json").read_text())
    assert isinstance(loaded, dict)
    return loaded


def scopes(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    accesses = manifest["requiredResourceAccess"][0]["resourceAccess"]
    assert isinstance(accesses, list)
    return accesses


@pytest.mark.parametrize("stage", [2, 3, 4, 5])
def test_the_shipped_applications_are_exactly_their_stage(stage: int) -> None:
    assert problems(app(stage), stage) == []


def test_stage_3_is_too_wide_for_stage_2_and_stage_2_too_narrow_for_3() -> None:
    assert problems(app(3), 2) == ["Chat.Read: not a permission of stage 2", "Mail.Read: not a permission of stage 2"]
    assert problems(app(2), 3) == ["Chat.Read: missing for stage 3", "Mail.Read: missing for stage 3"]


WRITE_SCOPES = {
    "Mail.ReadWrite",
    "Mail.ReadWrite.Shared",
    "Mail.Send",
    "Mail.Send.Shared",
    "Calendars.ReadWrite",
    "Calendars.ReadWrite.Shared",
    "Sites.Selected",
    # Not a write itself: the writes read GET /me, which Graph grants with User.Read.
    "User.Read",
}


def test_stage_4_is_stage_3_and_exactly_the_writes() -> None:
    """The list the application is created from: nothing but the reads of stage 3 and the seven write
    permissions and User.Read, delegated, never a `.All`, never an application permission."""
    assert STAGES[4] == STAGES[3] | WRITE_SCOPES
    named = {name for name, scope_id in SCOPES.items() if scope_id in {a["id"] for a in scopes(app(4))}}
    assert named == STAGES[4]
    assert {a["type"] for a in scopes(app(4))} == {"Scope"}
    assert not [name for name in STAGES[4] if name.endswith(".All")]
    assert len(scopes(app(4))) == len(STAGES[4]) == 12


def test_stage_4_is_too_wide_for_stage_3_and_stage_3_too_narrow_for_4() -> None:
    wide = problems(app(4), 3)
    assert wide == [f"{name}: not a permission of stage 3" for name in sorted(WRITE_SCOPES)]
    assert problems(app(3), 4) == [f"{name}: missing for stage 4" for name in sorted(WRITE_SCOPES)]


CHAT_SCOPES = {"Chat.Create", "ChatMessage.Send"}


def test_stage_5_is_stage_4_and_exactly_the_teams_message() -> None:
    """Two delegated permissions, the least privileged of Graph's "Create chat" and "Send message in a chat":
    never `Chat.ReadWrite`, never a `.All`, never an application permission."""
    assert STAGES[5] == STAGES[4] | CHAT_SCOPES
    named = {name for name, scope_id in SCOPES.items() if scope_id in {a["id"] for a in scopes(app(5))}}
    assert named == STAGES[5]
    assert {a["type"] for a in scopes(app(5))} == {"Scope"}
    assert len(scopes(app(5))) == len(STAGES[5]) == 14
    assert problems(app(5), 4) == [f"{name}: not a permission of stage 4" for name in sorted(CHAT_SCOPES)]
    assert problems(app(4), 5) == [f"{name}: missing for stage 5" for name in sorted(CHAT_SCOPES)]


def test_a_broad_write_permission_is_refused_at_stage_4() -> None:
    manifest = app(4)
    scopes(manifest).append({"id": "863451e7-0667-486c-a5d6-d135439485f0", "type": "Scope"})  # Files.ReadWrite.All
    assert problems(manifest, 4) == ["863451e7-0667-486c-a5d6-d135439485f0: not a permission of stage 4"]


def test_an_application_permission_is_refused() -> None:
    manifest = app(2)
    scopes(manifest)[0]["type"] = "Role"
    assert any("application permission" in p for p in problems(manifest, 2))


def test_entra_s_default_user_read_is_refused() -> None:
    manifest = app(2)
    scopes(manifest).append({"id": "e1fe6dd8-ba31-4d61-89e7-88639da4683d", "type": "Scope"})
    assert problems(manifest, 2) == ["User.Read: not a permission of stage 2"]


def test_another_api_is_refused() -> None:
    manifest = app(2)
    manifest["requiredResourceAccess"].append({"resourceAppId": "00000002-0000-0ff1-ce00-000000000000"})
    assert problems(manifest, 2) == [
        "a permission on another API than Microsoft Graph: 00000002-0000-0ff1-ce00-000000000000"
    ]


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda m: m.update(signInAudience="AzureADMultipleOrgs"), "single tenant"),
        (
            lambda m: m["web"].update(
                redirectUris=["http://tranibor.example.com/api/v1/me/connected-accounts/callback"]
            ),
            "https",
        ),
        (lambda m: m["web"].update(redirectUris=["https://tranibor.example.com/elsewhere"]), "ending with"),
        (lambda m: m["web"].update(redirectUris=[]), "no web redirect URI"),
        (lambda m: m.update(spa={"redirectUris": ["https://x.example/"]}), "spa redirect URIs"),
        (lambda m: m["web"]["implicitGrantSettings"].update(enableAccessTokenIssuance=True), "implicit grant"),
        (lambda m: m.update(isFallbackPublicClient=True), "public client"),
    ],
)
def test_the_application_s_other_rules(change: Any, says: str) -> None:
    manifest = copy.deepcopy(app(3))
    change(manifest)
    assert any(says in p for p in problems(manifest, 3)), problems(manifest, 3)


def test_the_shipped_files_name_graph_s_delegated_ids() -> None:
    for stage in (2, 3, 4, 5):
        (resource,) = app(stage)["requiredResourceAccess"]
        assert resource["resourceAppId"] == GRAPH_APP_ID
        assert {a["id"] for a in resource["resourceAccess"]} <= set(SCOPES.values())


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--stage", "3", str(ENTRA / "stage-3.json")]) == 0
    assert capsys.readouterr().out == "ok\n"
    assert main(["--stage", "2", str(ENTRA / "stage-3.json")]) == 1
    assert "Mail.Read: not a permission of stage 2" in capsys.readouterr().out
    assert main(["--stage", "4", str(ENTRA / "stage-4.json")]) == 0
    assert capsys.readouterr().out == "ok\n"
    assert main(["--stage", "3", str(ENTRA / "stage-4.json")]) == 1
    assert "Sites.Selected: not a permission of stage 3" in capsys.readouterr().out
    assert main(["--stage", "5", str(ENTRA / "stage-5.json")]) == 0
    assert capsys.readouterr().out == "ok\n"
