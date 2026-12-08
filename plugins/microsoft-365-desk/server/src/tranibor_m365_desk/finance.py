# SPDX-License-Identifier: Apache-2.0
"""A finance mailbox: the desk with configurable categories, attachment sorting, `forward` and the fraud rule.

The shared mailbox is the same as the IT desk's (a message is a request, polled, answered in its thread).
What a finance mailbox adds:

- **categories** (`M365_DESK_CATEGORIES`): the kinds of request it sorts its mail into, each with keywords.
  The server only SUGGESTS one (`fields.category` of a work item, `category` of each attachment): nothing
  acts on a category without a workflow's or a person's say;
- **`classify_attachments`**: what a message's attachments are (a PDF, an image, a spreadsheet, an archive,
  something unsafe), their suggested category and the folder they would be filed in. It reads names, types
  and sizes, never an attachment's content;
- **`forward`**: the message goes to a configured collection mailbox (`M365_DESK_FORWARD_TARGETS`, by name:
  the agent never types an address), once per governed action, under `human_approval`;
- **the fraud rule** (`fraud.py`): a message that asks to change bank details is a fraud risk. It carries the
  label `fraud-risk` and NOT the start label, so the platform never starts a run on it, and `reply`,
  `forward` and `classify_attachments` refuse it with `fraud_risk` however they are called.
  `flag_fraud_risk` marks it `Tranibor: Fraud risk` in the mailbox, where a person sees it.
"""

from __future__ import annotations

import re
from typing import Any

import structlog

from .config import FRAUD_LABEL, Category
from .errors import FraudRisk, Refused
from .fraud import Assessment, assess, fold
from .keys import MailKey, is_self_or_child, parse_key
from .microsoft import segment
from .text import body_text, clip
from .tracker import (
    ACTION_PROPERTY,
    CATEGORY_PREFIX,
    IMMUTABLE_IDS,
    MESSAGE_FIELDS,
    Desk,
    _dict,
    _prefix_of,
    _text_action,
    reference,
    state_of,
)

log = structlog.get_logger("tranibor_m365_desk.finance")

#: The state `flag_fraud_risk` writes: the category `Tranibor: Fraud risk`.
FRAUD_STATE = "Fraud risk"
FORWARD_COMMENT_MAX = 1000
MAX_ATTACHMENTS = 50
NAME_MAX = 200
#: How much of a body suggests a category (a quoted thread below is not the request).
CATEGORY_TEXT = 3000
ATTACHMENT_FIELDS = "id,name,contentType,size,isInline"

_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,8})$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_KIND_BY_EXTENSION = {
    "pdf": "pdf",
    **dict.fromkeys(("png", "jpg", "jpeg", "gif", "tif", "tiff", "bmp", "heic", "webp"), "image"),
    **dict.fromkeys(("xls", "xlsx", "csv", "ods"), "spreadsheet"),
    **dict.fromkeys(("doc", "docx", "odt", "rtf", "txt"), "document"),
    **dict.fromkeys(("zip", "rar", "7z", "gz", "tar"), "archive"),
    **dict.fromkeys(("eml", "msg"), "mail"),
    **dict.fromkeys(("xml", "json", "edi"), "data"),
}
#: Extensions that run, script, open in a browser or carry a macro: never filed, never opened by an agent.
_UNSAFE_EXTENSIONS = frozenset(
    {"exe", "com", "scr", "bat", "cmd", "msi", "dll", "jar", "js", "vbs", "wsf", "hta", "ps1", "lnk"}
    | {"iso", "img", "html", "htm", "xlsm", "docm", "pptm", "xlam"}
)


def attachment_kind(name: str, odata_type: str) -> tuple[str, bool]:
    """(kind, unsafe) of an attachment from its name and Graph type: nothing of its content is read."""
    if odata_type.endswith("itemAttachment"):
        return "mail", False
    if odata_type.endswith("referenceAttachment"):
        return "link", True  # a link to a cloud file: whatever it points to is not this mailbox's
    found = _EXTENSION.search(name)
    extension = found.group(1).lower() if found else ""
    if extension in _UNSAFE_EXTENSIONS:
        return _KIND_BY_EXTENSION.get(extension, "other"), True
    return _KIND_BY_EXTENSION.get(extension, "other"), False


def _hits(category: Category, folded: str) -> bool:
    return any(
        (word := fold(keyword)) and re.search(rf"(?<![a-z0-9]){re.escape(word)}", folded)
        for keyword in category.keywords
    )


def suggest_category(categories: tuple[Category, ...], headline: str, body: str = "") -> str | None:
    """The configured category a message suggests. The categories are tried in the order they are configured,
    so the specific ones go first (a claim about an invoice mentions the invoice): the first one one of whose
    keywords is in the `headline` (subject, attachment names) wins, else the first one found in the `body`."""
    for text in (fold(headline), fold(body)):
        found = next((c.name for c in categories if _hits(c, text)), None)
        if found:
            return found
    return None


def _clean(name: str) -> str:
    return clip(_CONTROL.sub(" ", name).strip(), NAME_MAX)


class FinanceDesk(Desk):
    """`Desk` that sorts, forwards and refuses what asks to change bank details."""

    # ─────────────────────────── the rule ───────────────────────────

    async def _attachment_rows(self, key: MailKey) -> list[dict[str, Any]]:
        found = await self.graph.request(
            "GET",
            f"{self._mailbox()}/messages/{segment(key.message_id)}/attachments",
            params={"$select": ATTACHMENT_FIELDS, "$top": str(MAX_ATTACHMENTS)},
            headers=IMMUTABLE_IDS,
        )
        rows = found.get("value")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    async def _judge(self, key: MailKey, message: dict[str, Any]) -> tuple[Assessment, list[dict[str, Any]]]:
        """The fraud rule on a message already read, and its attachments' rows (read only when it has any)."""
        rows = await self._attachment_rows(key) if message.get("hasAttachments") else []
        body = _dict(message.get("body"))
        text = body_text(str(body.get("content") or ""), body.get("contentType"))
        verdict = assess(str(message.get("subject") or ""), text, tuple(_clean(str(r.get("name") or "")) for r in rows))
        if not verdict.flagged and state_of(message.get("categories")) == FRAUD_STATE:
            verdict = Assessment(True, ("marked as a fraud risk by a person",))
        return verdict, rows

    async def _require_clear(self, key: MailKey) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The message and its attachments' rows, or `fraud_risk` when it asks to change bank details."""
        message = await self._mail(key, MESSAGE_FIELDS)
        verdict, rows = await self._judge(key, message)
        if verdict.flagged:
            log.warning("fraud_risk_refused", work_item=key.key)
            raise FraudRisk(
                f"{key.key} {verdict.reasons[0]}: it is not replied to, forwarded nor filed by the platform; "
                "a person handles it"
            )
        return message, rows

    async def _enrich_mail(self, key: MailKey, message: dict[str, Any], item: dict[str, Any]) -> None:
        verdict, rows = await self._judge(key, message)
        body = _dict(message.get("body"))
        text = body_text(str(body.get("content") or ""), body.get("contentType"))
        names = [_clean(str(r.get("name") or "")) for r in rows]
        item["fields"].update(
            {
                "fraud_risk": verdict.as_dict(),
                "category": suggest_category(
                    self.settings.categories,
                    " ".join((str(message.get("subject") or ""), *names)),
                    text[:CATEGORY_TEXT],
                ),
                "categories": [c.name for c in self.settings.categories],
            }
        )
        if verdict.flagged:
            # No start label: the platform never starts a run on it. The label says why a person is needed.
            item["labels"] = [FRAUD_LABEL]

    # ─────────────────────────── the reply ───────────────────────────

    async def _reply_mail(self, key: MailKey, text: str, action: str) -> dict[str, Any]:
        await self._require_clear(key)
        return await super()._reply_mail(key, text, action)

    # ─────────────────────────── attachments ───────────────────────────

    async def classify_attachments(self, key: str) -> dict[str, Any]:
        """What each attachment of a message is, its suggested category and the folder it would be filed in.
        Names, types and sizes only: no content, no download."""
        parsed = self._mail_key(key)
        message, rows = await self._require_clear(parsed)
        subject = str(message.get("subject") or "")
        names = [_clean(str(r.get("name") or "")) for r in rows]
        body = _dict(message.get("body"))
        text = body_text(str(body.get("content") or ""), body.get("contentType"))
        category = suggest_category(self.settings.categories, " ".join((subject, *names)), text[:CATEGORY_TEXT])
        attachments = []
        for row, name in zip(rows, names, strict=True):
            kind, unsafe = attachment_kind(name, str(row.get("@odata.type") or ""))
            size = row.get("size")
            attachments.append(
                {
                    "id": str(row.get("id") or ""),
                    "name": name,
                    "content_type": clip(str(row.get("contentType") or ""), 100),
                    "size": size if isinstance(size, int) and size >= 0 else 0,
                    "inline": bool(row.get("isInline")),
                    "kind": kind,
                    "unsafe": unsafe,
                    "category": suggest_category(self.settings.categories, name) or category,
                }
            )
        received = str(message.get("receivedDateTime") or "")
        year, month = (received[0:4], received[5:7]) if re.match(r"^\d{4}-\d{2}", received) else ("0000", "00")
        return {
            "key": parsed.key,
            "category": category,
            "folder": f"{category or 'unsorted'}/{year}/{month}",
            "attachments": attachments,
            "truncated": len(rows) >= MAX_ATTACHMENTS,
        }

    # ─────────────────────────── forward ───────────────────────────

    def _mail_key(self, key: str) -> MailKey:
        parsed = parse_key(key)
        if not isinstance(parsed, MailKey):
            raise Refused(f"{key!r} is not a mail of the shared mailbox (mail:<message id>)")
        if self.settings.mailbox is None:
            raise Refused("no shared mailbox is configured (M365_DESK_MAILBOX)")
        return parsed

    async def forward(
        self, key: str, target: str, comment: str | None, action_key: str | None, work_item_key: str | None
    ) -> dict[str, Any]:
        """Forwards the message, with its attachments, to a configured target, once per `action_key`, for
        the action's own work item only. Never a message that asks to change bank details."""
        parsed = self._mail_key(key)
        destination = self.settings.target(target)
        if destination is None:
            known = ", ".join(t.name for t in self.settings.forward_targets) or "none is configured"
            raise Refused(f"{target!r} is not a forward target of this desk ({known})")
        note = (comment or "").strip()
        if len(note) > FORWARD_COMMENT_MAX:
            raise Refused(f"a forward's comment is at most {FORWARD_COMMENT_MAX} characters ({len(note)} given)")
        if not work_item_key:
            raise Refused("a forward needs the action's work item (work_item_key, the platform's): none was given")
        if not is_self_or_child(key, work_item_key):
            raise Refused("a forward is made for the action's own work item (or its fan-out parent's) only")
        await self._require_clear(parsed)
        action = action_key or _text_action(key, f"{target}\x1f{note}")
        mark = f"forward:{action}"
        message = {
            "toRecipients": [{"emailAddress": {"address": destination.address}}],
            "ccRecipients": [],
            "bccRecipients": [],
            "singleValueExtendedProperties": [{"id": ACTION_PROPERTY, "value": mark}],
        }
        mailbox = self._mailbox()

        async def create() -> dict[str, Any]:
            return await self._create_draft(
                f"{mailbox}/messages/{segment(parsed.message_id)}/createForward",
                {"message": message, **({"comment": note} if note else {})},
                {"comment": note} if note else {},
                message,
                parsed,
            )

        message_id, sent = await self._send_marked(parsed, mark, create)
        return {
            "key": parsed.key,
            "target": destination.name,
            "channel": "mail",
            "id": f"forward:{reference(action)}",
            "message_id": message_id,
            "sent": sent,
        }

    # ─────────────────────────── the flag ───────────────────────────

    async def flag_fraud_risk(self, key: str, action_key: str | None) -> dict[str, Any]:
        """Marks the message `Tranibor: Fraud risk` in the mailbox, where a person sees it. Idempotent."""
        parsed = self._mail_key(key)
        message = await self._mail_if_there(parsed, "id,categories")
        if message is None:
            raise Refused(f"no message {parsed.key} in the shared mailbox")
        categories = [c for c in message.get("categories") or [] if isinstance(c, str)]
        wanted = f"{CATEGORY_PREFIX} {FRAUD_STATE}"
        action = action_key or _text_action(key, FRAUD_STATE)
        answer = {"key": parsed.key, "id": f"flag:{reference(action)}", "flagged": True, "state": FRAUD_STATE}
        if wanted in categories and state_of(categories) == FRAUD_STATE:
            return {**answer, "changed": False}
        kept = [c for c in categories if _prefix_of(c) is None]
        if not await self._patch_mail(parsed, {"categories": [*kept, wanted]}):
            raise Refused(f"no message {parsed.key} in the shared mailbox")
        log.info("fraud_risk_flagged", work_item=parsed.key)
        return {**answer, "changed": True}
