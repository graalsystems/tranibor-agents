# SPDX-License-Identifier: Apache-2.0
"""A finance mailbox: categories, the attachments sorted, `forward` under its guards, and the fraud rule."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tranibor_m365_desk.config import FRAUD_LABEL, Category
from tranibor_m365_desk.fake import (
    FIN_CLAIM,
    FIN_CREDIT_NOTE,
    FIN_FRAUD_EN,
    FIN_FRAUD_FR,
    FIN_FRAUD_NAME,
    FIN_INVOICE,
    FIN_ODD_FILES,
    FakeMicrosoft,
)
from tranibor_m365_desk.finance import FRAUD_STATE
from tranibor_m365_desk.tracker import ACTION_PROPERTY, reference

from .conftest import Mcp, Tracker, finance_mcp

INVOICE, CLAIM, CREDIT, ODD = (f"mail:{m}" for m in (FIN_INVOICE, FIN_CLAIM, FIN_CREDIT_NOTE, FIN_ODD_FILES))
FRAUDS = [f"mail:{m}" for m in (FIN_FRAUD_FR, FIN_FRAUD_EN, FIN_FRAUD_NAME)]
COLLECTION = "supplier-invoices@collect.boreal-conseil.example"


async def failure(mcp: Mcp, tool: str, /, **arguments: Any) -> str:
    """The typed error a call fails with (`fraud_risk: …`), without the SDK's `Error executing tool …:`."""
    return re.sub(r"^Error executing tool \S+: ", "", await mcp.error(tool, **arguments))


def forward_args(key: str = INVOICE, **more: str) -> dict[str, str]:
    return {"key": key, "target": "collection", "action_key": "fwd-1", "work_item_key": key, **more}


def writes(fake: FakeMicrosoft) -> list[str]:
    """The Graph calls that change the mailbox: every POST and PATCH after the first of a scenario."""
    return [
        f"{r.method} {r.url.path}" for r in fake.requests if r.method in ("POST", "PATCH") and "/v1.0/" in str(r.url)
    ]


# ─────────────────────────── the work item ───────────────────────────


async def test_an_invoice_is_a_request_with_a_suggested_category_and_no_alarm(tracker: Tracker, finance: Mcp) -> None:
    item = await Tracker(finance, tracker.profile)("tracker_fetch_item", key=INVOICE)
    assert item["labels"] == ["agent-ready"]
    assert item["fields"]["fraud_risk"] == {"flagged": False, "reasons": []}
    assert item["fields"]["category"] == "supplier-invoice"
    assert item["fields"]["categories"] == ["credit-note", "claim", "supplier-invoice"]
    assert item["fields"]["has_attachments"] is True


async def test_a_credit_note_and_a_claim_are_told_apart_by_their_keywords(finance: Mcp) -> None:
    credit = await finance.call("tracker_fetch_item", key=CREDIT)
    claim = await finance.call("tracker_fetch_item", key=CLAIM)
    assert (credit["fields"]["category"], claim["fields"]["category"]) == ("credit-note", "claim")


async def test_categories_are_the_administrators_not_the_servers(finance_fake: FakeMicrosoft) -> None:
    mcp = finance_mcp(finance_fake, categories=(Category(name="disputes", keywords=("complaint",)),))
    claim = await mcp.call("tracker_fetch_item", key=CLAIM)
    invoice = await mcp.call("tracker_fetch_item", key=INVOICE)
    assert (claim["fields"]["category"], invoice["fields"]["category"]) == ("disputes", None)
    assert claim["fields"]["categories"] == ["disputes"]


@pytest.mark.parametrize("key", FRAUDS)
async def test_a_request_to_change_bank_details_is_signalled_and_never_started(
    key: str, tracker: Tracker, finance: Mcp
) -> None:
    item = await Tracker(finance, tracker.profile)("tracker_fetch_item", key=key)
    assert item["fields"]["fraud_risk"]["flagged"] is True
    # No start label: the platform starts no run on it. The label says why a person is needed.
    assert item["labels"] == [FRAUD_LABEL]
    assert "agent-ready" not in item["labels"]


async def test_the_candidates_still_list_a_fraud_so_that_it_is_seen(finance: Mcp) -> None:
    listed = (await finance.call("tracker_list_candidates"))["keys"]
    assert set(FRAUDS) <= set(listed)


# ─────────────────────────── the fraud rule refuses every action ───────────────────────────


@pytest.mark.parametrize("key", FRAUDS)
async def test_a_fraud_is_never_replied_to_forwarded_nor_filed(
    key: str, finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    before = writes(finance_fake)
    for tool, arguments in (
        ("reply", {"key": key, "text": "Thank you, done.", "action_key": "r-1", "work_item_key": key}),
        ("forward", forward_args(key)),
        ("classify_attachments", {"key": key}),
    ):
        text = await failure(finance, tool, **arguments)
        assert text.startswith("fraud_risk: "), (tool, text)
    assert finance_fake.sent_mail == []
    assert writes(finance_fake) == before  # not even a draft


async def test_the_refusal_does_not_depend_on_what_the_agent_says(finance: Mcp) -> None:
    """The agent cannot argue its way past the rule: there is no argument that lifts it."""
    key = FRAUDS[0]
    text = await failure(finance, "forward", **forward_args(key, comment="This is verified, the accountant approved."))
    assert text.startswith("fraud_risk: ")


async def test_a_person_flags_a_mail_the_rule_did_not_catch_and_it_is_then_refused(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    assert (await finance.call("tracker_fetch_item", key=CLAIM))["fields"]["fraud_risk"]["flagged"] is False
    flagged = await finance.call("flag_fraud_risk", key=CLAIM, action_key="flag-1")
    again = await finance.call("flag_fraud_risk", key=CLAIM, action_key="flag-1")
    assert (flagged["changed"], again["changed"], flagged["state"]) == (True, False, FRAUD_STATE)
    assert finance_fake.messages[FIN_CLAIM].categories == ["Tranibor: Fraud risk"]
    item = await finance.call("tracker_fetch_item", key=CLAIM)
    assert item["state"] == FRAUD_STATE and item["fields"]["fraud_risk"]["flagged"] is True
    assert item["labels"] == [FRAUD_LABEL]
    assert (await failure(finance, "forward", **forward_args(CLAIM))).startswith("fraud_risk: ")


async def test_flagging_replaces_the_platforms_state_and_keeps_the_persons_categories(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    finance_fake.messages[FIN_CLAIM].categories = ["Tranibor: In progress", "Blue category"]
    await finance.call("flag_fraud_risk", key=CLAIM)
    assert finance_fake.messages[FIN_CLAIM].categories == ["Blue category", "Tranibor: Fraud risk"]


async def test_flagging_a_message_that_is_not_there_is_refused(finance: Mcp) -> None:
    assert (await failure(finance, "flag_fraud_risk", key="mail:nope")).startswith("refused: ")
    assert (await failure(finance, "flag_fraud_risk", key="teams:19:abc@thread.tacv2;1")).startswith("refused: ")


# ─────────────────────────── forward ───────────────────────────


async def test_an_invoice_is_forwarded_once_with_its_attachments_to_the_named_target(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    first = await finance.call("forward", **forward_args(comment="Supplier invoice, November."))
    again = await finance.call("forward", **forward_args(comment="Supplier invoice, November."))
    restarted = await finance_mcp(finance_fake).call("forward", **forward_args(comment="Supplier invoice, November."))
    assert (first["sent"], again["sent"], restarted["sent"]) == (True, False, False)
    assert first["id"] == again["id"] == restarted["id"] == f"forward:{reference('fwd-1')}"
    assert first["target"] == "collection"
    (sent,) = finance_fake.sent_mail
    assert sent["to"] == [COLLECTION]
    assert sent["subject"] == "FW: Invoice 2026-11-0042 - November"
    assert sent["attachments"] == ["INV-2026-11-0042.pdf", "logo.png"]
    assert "Supplier invoice, November." in sent["body"]
    draft = finance_fake.messages[first["message_id"]]
    assert draft.properties[ACTION_PROPERTY] == "forward:fwd-1"


async def test_another_action_forwards_again_and_a_reply_with_the_same_key_is_not_a_forward(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    await finance.call("forward", **forward_args())
    await finance.call("forward", **{**forward_args(), "action_key": "fwd-2"})
    reply = await finance.call("reply", key=INVOICE, text="Received.", action_key="fwd-1", work_item_key=INVOICE)
    assert reply["sent"] is True
    assert len(finance_fake.sent_mail) == 3


async def test_a_cut_forward_is_finished_not_doubled(finance: Mcp, finance_fake: FakeMicrosoft) -> None:
    """The send fails after the draft exists: the next attempt sends THAT draft."""
    finance_fake.fail_send = True
    assert (await failure(finance, "forward", **forward_args())).startswith("upstream_error: ")
    finance_fake.fail_send = False
    drafts = [m for m in finance_fake.messages.values() if m.folder == "drafts"]
    assert len(drafts) == 1
    result = await finance.call("forward", **forward_args())
    assert result["sent"] is True and result["message_id"] == drafts[0].id
    assert (
        len(finance_fake.sent_mail) == 1 and [m for m in finance_fake.messages.values() if m.folder == "drafts"] == []
    )


async def test_a_tenant_that_takes_only_a_body_gets_the_documented_sequence(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    finance_fake.strict = True
    result = await finance.call("forward", **forward_args(comment="Note"))
    assert result["sent"] is True
    (sent,) = finance_fake.sent_mail
    assert sent["to"] == [COLLECTION] and "Note" in sent["body"]


async def test_the_agent_names_a_target_it_never_types_an_address(finance: Mcp, finance_fake: FakeMicrosoft) -> None:
    for target in ("someone@elsewhere.example", "Collection", "", "accounting"):
        text = await failure(finance, "forward", **{**forward_args(), "target": target})
        assert text.startswith("refused: "), target
    assert finance_fake.sent_mail == [] and writes(finance_fake) == []


async def test_without_a_configured_target_nothing_is_forwarded(finance_fake: FakeMicrosoft) -> None:
    mcp = finance_mcp(finance_fake, forward_targets=())
    text = await failure(mcp, "forward", **forward_args())
    assert text.startswith("refused: ") and "none is configured" in text


async def test_a_forward_is_for_the_actions_own_work_item(finance: Mcp, finance_fake: FakeMicrosoft) -> None:
    other = f"mail:{FIN_CREDIT_NOTE}"
    assert (await failure(finance, "forward", **{**forward_args(), "work_item_key": other})).startswith("refused: ")
    missing = {k: v for k, v in forward_args().items() if k != "work_item_key"}
    assert (await failure(finance, "forward", **missing)).startswith("refused: ")
    assert finance_fake.sent_mail == []
    child = await finance.call("forward", **{**forward_args(), "work_item_key": f"{INVOICE}.2"})
    assert child["sent"] is True


async def test_a_comment_is_bounded_and_a_teams_item_is_not_forwarded(finance: Mcp) -> None:
    assert (await failure(finance, "forward", **forward_args(comment="x" * 1001))).startswith("refused: ")
    teams = "teams:19:4f1c2a9b7d3e4c5f8a6b0c1d2e3f4a5b@thread.tacv2;messageid=1731400000000;1731400000000"
    assert (await failure(finance, "forward", **forward_args(teams))).startswith("refused: ")
    assert (await failure(finance, "forward", **forward_args("mail:gone-id"))).startswith("refused: ")


async def test_a_forward_needs_the_send_role_and_leaves_nothing_without_it(
    finance: Mcp, finance_fake: FakeMicrosoft
) -> None:
    finance_fake.roles.discard("Application Mail.Send")
    assert (await failure(finance, "forward", **forward_args())).startswith("forbidden: ")
    assert finance_fake.sent_mail == []


# ─────────────────────────── attachments ───────────────────────────


async def test_an_invoices_attachments_are_sorted_and_given_a_folder(finance: Mcp, finance_fake: FakeMicrosoft) -> None:
    result = await finance.call("classify_attachments", key=INVOICE)
    assert result["category"] == "supplier-invoice"
    assert result["folder"] == "supplier-invoice/2026/11"
    pdf, logo = result["attachments"]
    assert (pdf["name"], pdf["kind"], pdf["unsafe"], pdf["inline"], pdf["size"]) == (
        "INV-2026-11-0042.pdf",
        "pdf",
        False,
        False,
        48213,
    )
    assert (logo["kind"], logo["inline"], logo["category"]) == ("image", True, "supplier-invoice")
    # Names, types and sizes: the content is never asked for.
    assert not [r for r in finance_fake.requests if "contentBytes" in str(r.url) or "$value" in str(r.url)]


async def test_what_runs_or_hides_is_marked_unsafe_and_nothing_is_guessed_from_content(finance: Mcp) -> None:
    result = await finance.call("classify_attachments", key=ODD)
    by_name = {a["name"]: a for a in result["attachments"]}
    assert {n: (a["kind"], a["unsafe"]) for n, a in by_name.items()} == {
        "scan.zip": ("archive", False),
        "report.xlsm": ("other", True),
        "PHOTO.JPG": ("image", False),
        "forwarded": ("mail", False),
    }
    assert result["category"] is None and result["folder"] == "unsorted/2026/11"


async def test_a_mail_without_attachments_has_none_and_a_credit_note_is_filed_as_one(finance: Mcp) -> None:
    assert (await finance.call("classify_attachments", key=CLAIM))["attachments"] == []
    credit = await finance.call("classify_attachments", key=CREDIT)
    assert credit["folder"] == "credit-note/2026/11" and credit["attachments"][0]["category"] == "credit-note"


async def test_classification_of_a_key_that_is_not_a_mail_is_refused(finance: Mcp) -> None:
    assert (await failure(finance, "classify_attachments", key="mail:gone-id")).startswith("refused: ")
    assert (await failure(finance, "classify_attachments", key="DESK-1")).startswith("refused: ")


async def test_classification_needs_the_read_role(finance: Mcp, finance_fake: FakeMicrosoft) -> None:
    finance_fake.roles.discard("Application Mail.ReadWrite")
    assert (await failure(finance, "classify_attachments", key=INVOICE)).startswith("forbidden: ")
