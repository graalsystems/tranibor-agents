# SPDX-License-Identifier: Apache-2.0
"""The five tools of `purchases/purchases@1`, independent of MCP and of the engine.

The ADV team keeps, for each business card, ONE purchase a year (`CB <entity> <initials> <year>`, a monthly
subscription of type "management: expenses", the supplier an internal company) and, each month, fills in that month's
payment: the month's total, "paid, complete file" or "paid, invoice to retrieve", `NA` as its number, the day it is
done, and one PDF of the month's card statement. These tools do the same, under a person's approval:

- `open_card_purchase` copies a model purchase (last year's) into a new one, January 1 to December 31, twelve months;
  BoondManager generates its twelve payments. A purchase with the exact title is `already_there`.
- `record_card_month` picks the month's payment (one nobody filled in, a scheduled or forecast one first; created when
  the month has none), writes the amounts, the state, the number, the day, the card as the method and a recap table
  with the marker `[tranibor-action:<digest>]` in its comments, reads it back, then attaches ONE recap PDF. A month
  whose payment carries a marker is `already_there`, whoever's key; a month a person filled in by hand is `refused`
  (`manual_entry`) unless `replace_manual`.

The idempotence by `action_key` within a process is `TimeBillingTools._write`'s; across a restart it is the system's
(the title, the marker).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from . import purchases as p
from .errors import BackendError, BoondError, NotSupported, Refused
from .pdf import render
from .profile import clean_output, decode_cursor, encode_cursor, money, parse_amount, parse_date, parse_month

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from .engines.base import PurchasesBackend

_TZ = ZoneInfo("Europe/Paris")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_SOURCE_ID = _ID
_CODE = re.compile(r"^[0-9]{1,9}$")
_SIGNED = re.compile(r"^-?\d{1,15}(\.\d{1,6})?$")
_UNSAFE_NAME = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")
MAX_LINES = 200
MAX_TITLE = 200
DEFAULT_PREFIX = "CB "
AMOUNTS = ("incl_tax_only", "excl_and_incl")
LINE_FIELDS = frozenset(
    {
        "source_id",
        "date",
        "label",
        "supplier",
        "category",
        "amount_excl_tax",
        "vat_amount",
        "amount_incl_tax",
        "receipt",
    }
)
LINE_REQUIRED = LINE_FIELDS - {"supplier"}


def paris_today() -> date:
    """The day the ADV team would write: Paris, not UTC."""
    return datetime.now(_TZ).date()


def _text(value: object, name: str, *, limit: int, required: bool = True) -> str:
    if not isinstance(value, str):
        raise Refused(f"{name} must be text")
    text = value.strip()
    if required and not text:
        raise Refused(f"{name} is required")
    if len(text) > limit:
        raise Refused(f"{name} is longer than {limit} characters")
    return text


def _identifier(value: object, name: str) -> str:
    text = _text(value, name, limit=64)
    if not _ID.match(text):
        raise Refused(f"{name} is not an identifier of the system: {text!r}")
    return text


def _code(value: object, name: str) -> str:
    text = _text(value, name, limit=9)
    if not _CODE.match(text):
        raise Refused(f"{name} is not a code of the system: {text!r}")
    return text


def _year(value: object, name: str = "year") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 2000 <= value <= 2100:
        raise Refused(f"{name} must be a year between 2000 and 2100, got {value!r}")
    return value


def _signed(value: object, name: str) -> Decimal:
    if not isinstance(value, str) or not _SIGNED.match(value.strip()):
        raise Refused(f"{name} must be a decimal number written as text with a point, got {value!r}")
    return Decimal(value.strip())


def card_lines(lines: object, month: str) -> list[p.CardLine]:
    """The month's lines, validated whole: one malformed line refuses the call, and nothing is written."""
    if not isinstance(lines, list) or not lines:
        raise Refused("no_lines: record_card_month needs at least one card payment")
    if len(lines) > MAX_LINES:
        raise Refused(f"too_many_lines: at most {MAX_LINES} card payments in one month")
    built: list[p.CardLine] = []
    seen: set[str] = set()
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict) or not set(line) >= LINE_REQUIRED:
            raise Refused(f"line {index} needs {', '.join(sorted(LINE_REQUIRED))}")
        if unknown := sorted(set(line) - LINE_FIELDS):
            raise Refused(f"line {index}: unknown field {unknown[0]!r}")
        source_id = _text(line["source_id"], f"line {index} source_id", limit=64)
        if not _SOURCE_ID.match(source_id):
            raise Refused(f"line {index} source_id is letters, digits and . _ : - (at most 64), got {source_id!r}")
        if source_id in seen:
            raise Refused(f"duplicate_source_id: {source_id!r} is given twice; nothing was written")
        seen.add(source_id)
        day = parse_date(line["date"], f"line {index} date").isoformat()
        if day[:7] != month:
            raise Refused(f"date_outside_month: line {index} ({source_id}) is dated {day}, not in {month}")
        excl = _signed(line["amount_excl_tax"], f"line {index} amount_excl_tax")
        vat = _signed(line["vat_amount"], f"line {index} vat_amount")
        incl = _signed(line["amount_incl_tax"], f"line {index} amount_incl_tax")
        if excl + vat != incl:
            raise Refused(
                f"amounts_do_not_add_up: line {index} ({source_id}): {excl} + {vat} is not {incl}; nothing was written"
            )
        if not isinstance(line["receipt"], bool):
            raise Refused(f"line {index} receipt must be true or false")
        supplier = line.get("supplier")
        built.append(
            p.CardLine(
                source_id=source_id,
                date=day,
                label=_text(line["label"], f"line {index} label", limit=200),
                category=_text(line["category"], f"line {index} category", limit=200, required=False),
                amount_excl_tax=excl,
                vat_amount=vat,
                amount_incl_tax=incl,
                receipt=line["receipt"],
                supplier=_text(supplier, f"line {index} supplier", limit=200, required=False) or None
                if supplier is not None
                else None,
            )
        )
    return built


def _preference(record: p.PaymentRecord) -> tuple[int, str, tuple[int, int, str]]:
    """Which payment of the month to write first: a scheduled or forecast one, then by date and id."""
    rank = 0 if record.state_id in p.UNFILLED_STATES else 1
    identifier = record.id
    key = (0, int(identifier), "") if identifier.isdigit() else (1, 0, identifier)
    return (rank, record.date or "", key)


class PurchaseTools:
    """Mixed into `TimeBillingTools`, which brings `_write` (the action_key's memory) and the backends."""

    _purchases: PurchasesBackend | None

    if TYPE_CHECKING:

        async def _write(
            self,
            operation: str,
            action_key: str | None,
            arguments: dict[str, Any],
            perform: Callable[[], Awaitable[dict[str, Any]]],
            *,
            replayed: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        ) -> dict[str, Any]: ...

    #: The day a payment is performed; a test pins it.
    today: Callable[[], date] = staticmethod(paris_today)

    @property
    def purchases(self) -> PurchasesBackend:
        if self._purchases is None:
            raise NotSupported("this server serves no purchases")
        return self._purchases

    # ─────────────────────────── reads ───────────────────────────

    async def get_purchase_settings(self) -> dict[str, Any]:
        words = await self.purchases.words()
        agencies = await self.purchases.agencies()

        def coded(entries: list[tuple[str, str]]) -> list[dict[str, str]]:
            return [{"id": key, "label": label} for key, label in entries]

        answer: dict[str, Any] = clean_output(
            {
                "payment_states": coded(words.payment_states),
                "purchase_states": coded(words.purchase_states),
                "purchase_types": coded(words.purchase_types),
                "payment_methods": coded(words.payment_methods),
                "agencies": coded(agencies),
            }
        )
        return answer

    async def list_card_purchases(
        self,
        year: int,
        title_prefix: str | None = None,
        agency_id: str | None = None,
        month: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        wanted_year = _year(year)
        prefix = DEFAULT_PREFIX if title_prefix is None else title_prefix
        if not isinstance(prefix, str) or not prefix.strip() or len(prefix) > 50:
            raise Refused("title_prefix is 1 to 50 characters")
        agency = _identifier(agency_id, "agency_id") if agency_id is not None else None
        term = parse_month(month, "month") if month is not None else None
        if term is not None and int(term[:4]) != wanted_year:
            raise Refused(f"month {term} is not in {wanted_year}")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise Refused("limit must be between 1 and 100")
        offset = decode_cursor(cursor) if cursor else 0
        words = await self.purchases.words()
        found: dict[str, p.PurchaseRecord] = {}
        for record in await self.purchases.search_purchases(prefix.strip()):
            if record.title.casefold().startswith(prefix.casefold()):
                found.setdefault(record.id, record)
        kept: list[p.PurchaseRecord] = []
        for record in sorted(found.values(), key=p.by_title_then_id):
            if record.year is not None and record.year != wanted_year:
                continue  # the title or the row says another year: no detail read
            whole = await self.purchases.purchase(record.id)
            if whole.year != wanted_year or (agency is not None and whole.agency_id != agency):
                continue
            kept.append(whole)
        page = kept[offset : offset + limit]
        purchases = []
        for record in page:
            rows = await self.purchases.payments(record.id, details_for=term or "*")
            if term is not None:
                rows = [r for r in rows if r.month == term]
            purchases.append(p.purchase(record, rows, words))
        end = offset + len(page)
        answer: dict[str, Any] = clean_output(
            {
                "purchases": purchases,
                "total": len(kept),
                "next_cursor": encode_cursor(end) if end < len(kept) else None,
            }
        )
        return answer

    # ─────────────────────────── writes ───────────────────────────

    async def open_card_purchase(
        self,
        title: str,
        year: int,
        model_purchase_id: str,
        forecast_excl_tax: str | None = None,
        action_key: str | None = None,
    ) -> dict[str, Any]:
        name = _text(title, "title", limit=MAX_TITLE)
        wanted_year = _year(year)
        model_id = _identifier(model_purchase_id, "model_purchase_id")
        forecast = (
            money(parse_amount(forecast_excl_tax, "forecast_excl_tax", positive=False))
            if forecast_excl_tax is not None
            else None
        )

        async def perform() -> dict[str, Any]:
            words = await self.purchases.words()
            same = sorted(
                (r for r in await self.purchases.search_purchases(name) if r.title.strip() == name),
                key=p.by_title_then_id,
            )
            if same:
                rows = await self.purchases.payments(same[0].id, details_for=None)
                return {
                    "purchase_id": same[0].id,
                    "title": name,
                    "outcome": "already_there",
                    "payments": p.payments_by_month(rows, words),
                }
            model = await self.purchases.purchase(model_id)
            amount = forecast if forecast is not None else model.forecast_excl_tax
            if amount in (None, ""):
                raise Refused(f"no_forecast: the model {model_id} has no amount; give forecast_excl_tax")
            new = p.NewPurchase(
                title=name,
                start_date=f"{wanted_year}-01-01",
                end_date=f"{wanted_year}-12-31",
                quantity="12",
                forecast_excl_tax=money(Decimal(str(amount))),
                comments=p.marker_line(str(action_key)),
                type_id=model.type_id,
                state_id=model.state_id,
                agency_id=model.agency_id,
                company_id=model.company_id,
                contact_id=model.contact_id,
                main_manager_id=model.main_manager_id,
                tax_rate=model.tax_rate,
                subscription=model.subscription,
                payment_method=model.payment_method,
            )
            created = await self.purchases.create_purchase(new)
            rows = await self.purchases.payments(created, details_for=None)
            return {
                "purchase_id": created,
                "title": name,
                "outcome": "created",
                "payments": p.payments_by_month(rows, words),
            }

        def replayed(first: dict[str, Any]) -> dict[str, Any]:
            first["outcome"] = "already_there"
            return first

        return await self._write(
            "open_card_purchase",
            action_key,
            {"title": name, "year": wanted_year, "model_purchase_id": model_id, "forecast_excl_tax": forecast},
            perform,
            replayed=replayed,
        )

    async def record_card_month(
        self,
        purchase_id: str,
        month: str,
        lines: list[dict[str, Any]],
        amounts: str | None = None,
        state_complete: str | None = None,
        state_incomplete: str | None = None,
        number: str | None = None,
        document_title: str | None = None,
        attach_recap: bool | None = None,
        replace_manual: bool | None = None,
        action_key: str | None = None,
    ) -> dict[str, Any]:
        pid = _identifier(purchase_id, "purchase_id")
        term = parse_month(month, "month")
        built = card_lines(lines, term)
        mode = amounts if amounts is not None else "incl_tax_only"
        if mode not in AMOUNTS:
            raise Refused(f"amounts must be one of {', '.join(AMOUNTS)}, got {amounts!r}")
        complete = _code(state_complete, "state_complete") if state_complete is not None else p.STATE_PAID_COMPLETE
        incomplete = (
            _code(state_incomplete, "state_incomplete")
            if state_incomplete is not None
            else p.STATE_PAID_INVOICE_TO_RETRIEVE
        )
        reference = _text(number, "number", limit=50, required=False) if number is not None else p.DEFAULT_NUMBER
        given_title = _text(document_title, "document_title", limit=120) if document_title is not None else None
        if given_title is not None and _UNSAFE_NAME.search(given_title):
            raise Refused('document_title holds a character a file name cannot (\\ / : * ? " < > |)')
        attach = True if attach_recap is None else attach_recap
        replace = False if replace_manual is None else replace_manual
        for flag, name in ((attach, "attach_recap"), (replace, "replace_manual")):
            if not isinstance(flag, bool):
                raise Refused(f"{name} must be true or false")
        total_excl = sum((line.amount_excl_tax for line in built), Decimal(0))
        total_incl = sum((line.amount_incl_tax for line in built), Decimal(0))
        if total_incl < 0 or total_excl < 0:
            raise Refused(f"negative_total: the month's total is {money(total_incl)}; refunds exceed the payments")
        state = complete if all(line.receipt for line in built) else incomplete
        if mode == "incl_tax_only":
            written_excl, written_incl, rates = money(total_incl), money(total_incl), ["0"]
        else:
            written_excl, written_incl, rates = money(total_excl), money(total_incl), None

        async def perform() -> dict[str, Any]:
            words = await self.purchases.words()
            known = {key for key, _ in words.payment_states}
            if known and state not in known:
                raise Refused(
                    f"unknown_state: {state} is not a payment state of this BoondManager "
                    f"(see get_purchase_settings); nothing was written"
                )
            purchase = await self.purchases.purchase(pid)
            month_payments = [r for r in await self.purchases.payments(pid, details_for=term) if r.month == term]
            for record in sorted(month_payments, key=_preference):
                if record.marker is not None:
                    return _answer(
                        pid,
                        term,
                        record,
                        words,
                        lines=len(built),
                        outcome="already_there",
                        reason=f"already_recorded: le paiement {record.id} de {term} est déjà enregistré par "
                        "Tranibor ; rien n'a été écrit.",
                    )
            free = sorted((r for r in month_payments if not r.filled_by_hand), key=_preference)
            target = free[0] if free else None
            if target is None and month_payments:
                if not replace:
                    first = sorted(month_payments, key=_preference)[0]
                    return _answer(
                        pid,
                        term,
                        first,
                        words,
                        lines=len(built),
                        outcome="refused",
                        reason=f"manual_entry: le paiement {first.id} de {term} est déjà saisi à la main (numéro ou "
                        "justificatif) ; rien n'a été écrit. Pour le remplacer, relancer avec replace_manual.",
                    )
                target = sorted(month_payments, key=_preference)[0]
            heading = p.recap_heading(purchase.title, term)
            rows = p.recap_rows(heading, built)
            first_day, last_day = p.month_bounds(term)
            write = p.PaymentWrite(
                state_id=state,
                amount_excl_tax=written_excl,
                amount_incl_tax=written_incl,
                number=reference,
                performed_date=self.today().isoformat(),
                comments=p.comments(rows, str(action_key)),
                tax_rates=rates,
                date=first_day if target is None else None,
                start_date=first_day if target is None else None,
                end_date=last_day if target is None else None,
            )
            if target is None:
                payment_id = await self.purchases.create_payment(pid, write)
                created = True
            else:
                payment_id = target.id
                await self.purchases.update_payment(payment_id, write)
                created = False
            after = await self.purchases.payment(payment_id)
            if after.marker != p.key_digest(str(action_key)):
                raise BackendError(
                    f"the payment {payment_id} read after the write does not hold this action's marker: check it in "
                    "BoondManager before proposing the month again"
                )
            document_id: str | None = None
            if attach:
                filename = (given_title or p.document_title(purchase.title, term, total_incl)) + ".pdf"
                before = after.files
                try:
                    document_id = await self.purchases.attach_document(payment_id, filename, render(rows))
                    after = await self.purchases.payment(payment_id)
                except BoondError as error:
                    raise BackendError(
                        f"the payment {payment_id} of {term} is recorded, but the recap PDF could not be attached "
                        f"({error}); attach it by hand: proposing the month again answers already_there"
                    ) from error
                if after.files <= before:
                    raise BackendError(
                        f"the payment {payment_id} of {term} is recorded, but no document shows on it after the "
                        "upload; check it in BoondManager and attach the recap by hand"
                    )
            return _answer(
                pid,
                term,
                after,
                words,
                lines=len(built),
                outcome="recorded",
                created=created,
                document_id=document_id,
            )

        return await self._write(
            "record_card_month",
            action_key,
            {
                "purchase_id": pid,
                "month": term,
                "lines": [vars(line) for line in built],
                "amounts": mode,
                "state": state,
                "number": reference,
                "document_title": given_title,
                "attach_recap": attach,
                "replace_manual": replace,
            },
            perform,
        )


def _answer(
    purchase_id: str,
    month: str,
    record: p.PaymentRecord,
    words: p.Words,
    *,
    lines: int,
    outcome: str,
    reason: str | None = None,
    created: bool = False,
    document_id: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "purchase_id": purchase_id,
        "payment_id": record.id,
        "month": month,
        "payment_created": created,
        "amount_excl_tax": p.amount(record.amount_excl_tax),
        "amount_incl_tax": p.amount(record.amount_incl_tax),
        "lines": lines,
        "document_id": document_id,
        "outcome": outcome,
    }
    state = words.label("payment_states", record.state_id)
    if state is not None:
        out["state"] = state
    if reason is not None:
        out["reason"] = reason
    return out


__all__ = ["PurchaseTools", "card_lines", "paris_today"]
