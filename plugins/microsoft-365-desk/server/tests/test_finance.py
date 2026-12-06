# SPDX-License-Identifier: Apache-2.0
"""A finance mailbox on the fake's scene `finance`: categories, a forward to an allowed address only, the
filing of attachments, and the fraud rule — a request to change bank details is flagged, never processed."""

from __future__ import annotations

import pytest

from tranibor_m365_desk.app import Runtime, build_server
from tranibor_m365_desk.config import FAKE_FILING_DRIVE_ID, Settings
from tranibor_m365_desk.fake import (
    INVOICE_IBAN,
    INVOICE_PDF,
    MAIL_BANK_CHANGE,
    MAIL_INVOICE,
    MAIL_TAKEN,
    NEW_IBAN,
    FakeMicrosoft,
)
from tranibor_m365_desk.finance import BANK_DETAILS_CHANGE, MASK, file_name, fraud_signals, mask
from tranibor_m365_desk.tracker import reference

from .conftest import Mcp, Tracker, no_sleep

INVOICE = f"mail:{MAIL_INVOICE}"
BANK_CHANGE = f"mail:{MAIL_BANK_CHANGE}"
COLLECT = "collect@invoices.example.test"


@pytest.fixture
def settings() -> Settings:
    return Settings.from_env({"M365_DESK_FAKE": "1", "M365_DESK_FAKE_SCENE": "finance"})


@pytest.fixture
def fake() -> FakeMicrosoft:
    return FakeMicrosoft(scene="finance")


async def pdf_id(mcp: Mcp, key: str = INVOICE) -> str:
    listed = await mcp.call("list_attachments", key=key)
    return next(a["id"] for a in listed["attachments"] if a["name"].endswith(".pdf"))


# ─────────────────────────── reading ───────────────────────────


async def test_an_invoice_is_read_with_its_iban_masked_and_no_signal(tracker: Tracker, fake: FakeMicrosoft) -> None:
    fake.messages[MAIL_INVOICE].subject += f" (IBAN {INVOICE_IBAN})"
    item = await tracker("tracker_fetch_item", key=INVOICE)
    assert INVOICE_IBAN not in item["body"] and MASK in item["body"]
    assert item["title"] == f"Facture F-2026-0457 - Atelier Nord (IBAN {MASK})"
    assert "F-2026-0457" in item["body"]
    assert item["fields"]["fraud_signals"] == []
    assert item["fields"]["category"] is None
    assert item["fields"]["has_attachments"] is True


async def test_a_bank_details_change_is_flagged_and_its_iban_masked(tracker: Tracker) -> None:
    item = await tracker("tracker_fetch_item", key=BANK_CHANGE)
    assert item["fields"]["fraud_signals"] == [BANK_DETAILS_CHANGE]
    assert NEW_IBAN not in item["body"] and MASK in item["body"]


async def test_the_finance_messages_are_candidates(tracker: Tracker) -> None:
    keys = (await tracker("tracker_list_candidates"))["keys"]
    assert keys[:2] == [BANK_CHANGE, INVOICE]


async def test_attachments_are_listed_without_their_content(mcp: Mcp) -> None:
    listed = await mcp.call("list_attachments", key=INVOICE)
    assert [(a["name"], a["kind"], a["content_type"], a["is_inline"]) for a in listed["attachments"]] == [
        ("F-2026-0457.pdf", "file", "application/pdf", False),
        ("logo.png", "file", "image/png", True),
    ]
    assert listed["attachments"][0]["size"] == len(INVOICE_PDF)
    assert not [a for a in listed["attachments"] if "contentBytes" in a or "content" in a]


async def test_a_teams_message_has_no_attachment_tool(mcp: Mcp) -> None:
    from tranibor_m365_desk.fake import CONVERSATION_ID, ROOT_ID

    error = await mcp.error("list_attachments", key=f"teams:{CONVERSATION_ID};{ROOT_ID}")
    assert "refused:" in error and "Teams" in error


# ─────────────────────────── categories ───────────────────────────


async def test_a_category_replaces_another_configured_one_and_keeps_the_rest(mcp: Mcp, fake: FakeMicrosoft) -> None:
    fake.messages[MAIL_INVOICE].categories = ["Tranibor: In progress", "Red category", "Other"]
    first = await mcp.call("set_category", key=INVOICE, category="supplier invoice")
    again = await mcp.call("set_category", key=INVOICE, category="Supplier invoice")
    assert (first, again["changed"]) == ({"key": INVOICE, "category": "Supplier invoice", "changed": True}, False)
    assert fake.messages[MAIL_INVOICE].categories == ["Tranibor: In progress", "Red category", "Supplier invoice"]
    item = await mcp.call("tracker_fetch_item", key=INVOICE)
    assert (item["fields"]["category"], item["state"]) == ("Supplier invoice", "In progress")


async def test_a_category_not_configured_is_refused(mcp: Mcp, fake: FakeMicrosoft) -> None:
    error = await mcp.error("set_category", key=INVOICE, category="Tranibor: Done")
    assert "refused:" in error and "Supplier invoice" in error
    assert fake.messages[MAIL_INVOICE].categories == []


# ─────────────────────────── forward ───────────────────────────


async def test_an_invoice_is_forwarded_once_with_its_attachments(mcp: Mcp, fake: FakeMicrosoft) -> None:
    arguments = {"key": INVOICE, "to": COLLECT.upper(), "action_key": "f1", "work_item_key": INVOICE}
    first = await mcp.call("forward", **arguments, comment="Invoice for the accounting system.")
    again = await mcp.call("forward", **arguments, comment="Invoice for the accounting system.")
    restarted = Mcp(build_server(Runtime(Settings.from_env({"M365_DESK_FAKE": "1"}), fake=fake, sleep=no_sleep)))
    after_a_restart = await restarted.call("forward", **arguments)
    assert (first["sent"], again["sent"], after_a_restart["sent"]) == (True, False, False)
    assert first["id"] == after_a_restart["id"] == f"forward:{reference('forward:f1')}"
    [sent] = fake.sent_mail
    assert sent["to"] == [COLLECT]
    assert sent["subject"] == "FW: Facture F-2026-0457 - Atelier Nord"
    assert sent["attachments"] == ["F-2026-0457.pdf", "logo.png"]
    assert sent["body"].startswith("Invoice for the accounting system.")


async def test_a_strict_graph_gets_the_documented_sequence(mcp: Mcp, fake: FakeMicrosoft) -> None:
    fake.strict = True
    answer = await mcp.call("forward", key=INVOICE, to=COLLECT, action_key="f2", work_item_key=INVOICE)
    assert answer["sent"] is True
    assert fake.sent_mail[0]["to"] == [COLLECT]
    again = await mcp.call("forward", key=INVOICE, to=COLLECT, action_key="f2", work_item_key=INVOICE)
    assert again["sent"] is False and len(fake.sent_mail) == 1


@pytest.mark.parametrize(
    ("arguments", "why"),
    [
        ({"to": "someone@elsewhere.example.test", "work_item_key": INVOICE}, "not an address"),
        ({"to": COLLECT}, "work item"),
        ({"to": COLLECT, "work_item_key": f"mail:{MAIL_TAKEN}"}, "own work item"),
        ({"to": COLLECT, "work_item_key": INVOICE, "comment": f"Pay to {NEW_IBAN}"}, "bank details"),
        ({"to": COLLECT, "work_item_key": INVOICE, "comment": "x" * 4001}, "at most"),
    ],
)
async def test_a_forward_outside_the_rules_is_refused_before_anything_is_sent(
    mcp: Mcp, fake: FakeMicrosoft, arguments: dict[str, str], why: str
) -> None:
    error = await mcp.error("forward", key=INVOICE, action_key="f3", **arguments)
    assert "refused:" in error and why in error
    assert fake.sent_mail == []
    assert not [r for r in fake.requests if r.url.path.endswith("/createForward")]


# ─────────────────────────── filing ───────────────────────────


async def test_an_attachment_is_filed_once_and_never_overwritten(mcp: Mcp, fake: FakeMicrosoft) -> None:
    attachment = await pdf_id(mcp)
    first = await mcp.call("file_attachment", key=INVOICE, attachment_id=attachment, folder="Supplier invoices/2026-12")
    again = await mcp.call("file_attachment", key=INVOICE, attachment_id=attachment, folder="Supplier invoices/2026-12")
    path = "Mailbox attachments/Supplier invoices/2026-12/F-2026-0457.pdf"
    assert (first["filed"], again["filed"], first["path"], first["item_id"]) == (
        True,
        False,
        path,
        again["item_id"],
    )
    assert fake.drive_files[path]["content"] == INVOICE_PDF
    assert fake.drive_files[path]["content_type"] == "application/pdf"
    assert first["web_url"].startswith("https://contoso.sharepoint.com/")
    put = next(r for r in fake.requests if r.method == "PUT")
    assert f"/drives/{FAKE_FILING_DRIVE_ID.replace('!', '%21')}/root:/" in put.url.raw_path.decode()


async def test_another_file_of_the_same_name_is_refused_not_overwritten(mcp: Mcp, fake: FakeMicrosoft) -> None:
    path = "Mailbox attachments/F-2026-0457.pdf"
    fake.drive_files[path] = {"id": "01OTHER", "name": "F-2026-0457.pdf", "size": 3, "content": b"old", "webUrl": "u"}
    error = await mcp.error("file_attachment", key=INVOICE, attachment_id=await pdf_id(mcp))
    assert "refused:" in error and "nothing was overwritten" in error
    assert fake.drive_files[path]["content"] == b"old"


@pytest.mark.parametrize("folder", ["../Payroll", "Supplier invoices/../../HR", "a/b/c/d/e/f/g", "x:y"])
async def test_a_folder_outside_the_filing_root_is_refused(mcp: Mcp, fake: FakeMicrosoft, folder: str) -> None:
    error = await mcp.error("file_attachment", key=INVOICE, attachment_id=await pdf_id(mcp), folder=folder)
    assert "refused:" in error and "folder" in error
    assert fake.drive_files == {}


async def test_without_a_document_library_filing_is_refused(fake: FakeMicrosoft) -> None:
    settings = Settings.from_env({"M365_DESK_FAKE": "1"}).model_copy(update={"filing_drive_id": None})
    mcp = Mcp(build_server(Runtime(settings, fake=fake, sleep=no_sleep)))
    error = await mcp.error("file_attachment", key=INVOICE, attachment_id=await pdf_id(mcp))
    assert "refused:" in error and "M365_DESK_FILING_DRIVE_ID" in error


# ─────────────────────────── the fraud rule ───────────────────────────


async def test_a_bank_details_change_is_never_forwarded_filed_nor_replied_to(mcp: Mcp, fake: FakeMicrosoft) -> None:
    rib = await pdf_id(mcp, BANK_CHANGE)
    refusals = [
        await mcp.error("forward", key=BANK_CHANGE, to=COLLECT, action_key="x1", work_item_key=BANK_CHANGE),
        await mcp.error("file_attachment", key=BANK_CHANGE, attachment_id=rib),
        await mcp.error("reply", key=BANK_CHANGE, text="Noted.", action_key="x2", work_item_key=BANK_CHANGE),
    ]
    assert all(r.find("refused:") >= 0 and "fraud risk" in r for r in refusals), refusals
    assert (fake.sent_mail, fake.drive_files) == ([], {})
    writes = [r for r in fake.requests if r.method in ("POST", "PUT", "PATCH") and r.url.host == "graph.microsoft.com"]
    assert writes == []


async def test_a_flagged_message_may_still_be_classified_for_a_person(mcp: Mcp, fake: FakeMicrosoft) -> None:
    await mcp.call("set_category", key=BANK_CHANGE, category="Other")
    assert fake.messages[MAIL_BANK_CHANGE].categories == ["Other"]


async def test_a_reply_never_carries_an_iban(mcp: Mcp, fake: FakeMicrosoft) -> None:
    error = await mcp.error(
        "reply", key=INVOICE, text=f"Our IBAN is {INVOICE_IBAN}.", action_key="r1", work_item_key=INVOICE
    )
    assert "refused:" in error and "bank details" in error
    assert fake.sent_mail == []


@pytest.mark.parametrize(
    "text",
    [
        "Nous avons changé de banque, voici notre RIB",
        "Voici notre nouveau RIB",
        "Changement de RIB",
        "Mise à jour de nos coordonnées bancaires",
        "Please note our bank details have changed",
        "Kindly update your records with our new banking details",
        "Onze bankgegevens zijn gewijzigd",
        "Unsere Bankverbindung hat sich geändert",
    ],
)
def test_bank_details_changes_are_signals(text: str) -> None:
    assert fraud_signals(text) == [BANK_DETAILS_CHANGE]


@pytest.mark.parametrize(
    "text",
    [
        "Facture F-2026-114 en pièce jointe",
        "Merci de régler sur le RIB habituel",
        f"Nouvelle facture : paiement par virement, IBAN {INVOICE_IBAN}",
        "Bank holiday: change of schedule",
    ],
)
def test_an_ordinary_invoice_is_not_a_signal(text: str) -> None:
    assert fraud_signals(text) == []


def test_masking_and_file_names() -> None:
    assert mask(f"IBAN {NEW_IBAN}, merci") == f"IBAN {MASK}, merci"
    assert mask("FR76 too short") == "FR76 too short"
    assert file_name("../Facture: n°12?.pdf") == "_Facture_ n°12_.pdf"
    assert file_name(" . ") == "attachment"
    long = file_name("x" * 300 + ".pdf")
    assert len(long) == 120 and long.endswith(".pdf")


REAL = {
    "M365_DESK_TENANT_ID": "0f6f2f1c-1111-4222-8333-444455556666",
    "M365_DESK_CLIENT_ID": "0f6f2f1c-1111-4222-8333-444455556667",
    "M365_DESK_CLIENT_SECRET": "s",
    "M365_DESK_MAILBOX": "adv@contoso.example.test",
}


def test_a_finance_configuration_is_read_as_the_platform_renders_it() -> None:
    settings = Settings.from_env(
        {
            **REAL,
            "M365_DESK_CATEGORIES": '["Supplier invoice", "Other", "Other"]',
            "M365_DESK_FORWARD_TO": "Collect@Invoices.example.test, archive@contoso.example.test",
            "M365_DESK_FILING_DRIVE_ID": "b!abcdefghij_KLMNOP-123",
            "M365_DESK_FILING_ROOT": "/Finance/Inbox attachments/",
        }
    )
    assert settings.categories == ("Supplier invoice", "Other")
    assert settings.forward_to == ("collect@invoices.example.test", "archive@contoso.example.test")
    assert (settings.filing_drive_id, settings.filing_root) == ("b!abcdefghij_KLMNOP-123", "Finance/Inbox attachments")
    assert Settings.from_env(REAL).categories == () and Settings.from_env(REAL).forward_to == ()


@pytest.mark.parametrize(
    ("variable", "value", "why"),
    [
        ("M365_DESK_CATEGORIES", '["Tranibor: Done"]', "M365_DESK_CATEGORIES"),
        ("M365_DESK_CATEGORIES", '["a", 1]', "JSON list"),
        ("M365_DESK_FORWARD_TO", "not-an-address", "M365_DESK_FORWARD_TO"),
        ("M365_DESK_FILING_DRIVE_ID", "C:/share", "M365_DESK_FILING_DRIVE_ID"),
        ("M365_DESK_FILING_ROOT", "../outside", "M365_DESK_FILING_ROOT"),
    ],
)
def test_a_finance_configuration_out_of_shape_refuses_to_start(variable: str, value: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        Settings.from_env({**REAL, variable: value})


def test_an_unknown_scene_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="M365_DESK_FAKE_SCENE"):
        Settings.from_env({"M365_DESK_FAKE": "1", "M365_DESK_FAKE_SCENE": "payroll"})
