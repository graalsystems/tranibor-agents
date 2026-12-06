# SPDX-License-Identifier: Apache-2.0
"""A finance mailbox's rules: bank details never pass, and a request to change them is a fraud signal.

- **Masking**: IBAN-shaped text (a registered country code, two check digits, the country's length) in a
  subject or a body the server returns is replaced by `MASK`. An agent never reads one, so it never copies
  one into a reply, a forward or a document.
- **The fraud rule**: a message that asks to change, confirm or use other bank details (the usual opening
  of a payment fraud: "our bank details have changed") carries the signal `bank_details_change` in
  `fields.fraud_signals`. Such a message is flagged and never processed: `reply`, `forward` and
  `file_attachment` refuse it. A person handles it out of band, by calling the supplier on a known number.
- **Names and folders**: what `file_attachment` writes into the document library, sanitised.

Matching is on words, in French, English, Dutch and German: a rule that misses a phrasing lets the message
through to a person, who reads it anyway; a rule that matches too much only stops automation.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

MASK = "[bank detail removed]"
BANK_DETAILS_CHANGE = "bank_details_change"
#: The country codes and lengths of the IBAN registry (SWIFT, release 2024).
_IBAN_REGISTRY = (
    "AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DK18 DO28 EE20 EG29 "
    "ES24 FI18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 "
    "LB28 LC32 LI21 LT20 LU20 LV21 MC27 MD24 ME22 MK19 MR27 MT31 MU30 NL18 NO15 PK24 PL28 PS29 PT25 QA29 "
    "RO24 RS22 SA24 SC31 SE24 SI19 SK24 SM27 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20"
)
IBAN_LENGTHS = {entry[:2]: int(entry[2:]) for entry in _IBAN_REGISTRY.split()}
_IBAN_CANDIDATE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})(\d{2})((?:[ -]?[A-Za-z0-9]){11,30})")
#: Words that name bank details.
_BANK = (
    r"(?:rib|iban|bic|swift|"
    r"coordonn[ée]es? bancaires?|compte bancaire|relev[ée] d'identit[ée] bancaire|domiciliation bancaire|"
    r"bank (?:details?|account|information|info|coordinates)|banking (?:details?|information)|"
    r"account (?:details?|number)|"
    r"bankgegevens|bankrekening(?:nummer)?|rekeningnummer|"
    r"bankverbindung|kontoverbindung|bankdaten|kontonummer)"
)
#: Words that say they change; with these, "banque" or "bank" alone is enough ("nous avons changé de banque").
_CHANGE = (
    r"(?:chang\w*|modifi\w*|mis(?:e|es)? à jour|mettre à jour|actualis\w*|remplac\w*|"
    r"updat\w*|switch\w*|replac\w*|amend\w*|"
    r"gewijzigd|wijzig\w*|veranderd|aangepast|geändert|änder\w*|aktualisiert)"
)
#: Words that say they are other ones: only right before the bank word ("nouveau RIB", "new bank account"),
#: so "nouvelle facture, payable sur l'IBAN…" is not a signal.
_OTHER = r"(?:nouve(?:au|l|lle|aux|lles)|autres?|new|different|other|nieuw\w*|andere|neu\w*)"
_BANK_OR_BANK = rf"(?:{_BANK}|banque|bank)"
_BANK_CHANGE = re.compile(
    rf"\b{_CHANGE}(?:\W+\w+){{0,4}}?\W+{_BANK_OR_BANK}\b"
    rf"|\b{_BANK}(?:\W+\w+){{0,5}}?\W+{_CHANGE}\b"
    rf"|\b{_OTHER}(?:\W+\w+)?\W+{_BANK}\b",
    re.IGNORECASE,
)
#: A name the document library accepts: no character SharePoint refuses, no leading dot or space.
_UNSAFE_NAME = re.compile(r'[\x00-\x1f"*:<>?/\\|#%~&{}]+')
MAX_NAME = 120


def iban_spans(text: str) -> list[tuple[int, int]]:
    """Where `text` holds IBAN-shaped runs, separators included."""
    spans = []
    for match in _IBAN_CANDIDATE.finditer(text):
        length = IBAN_LENGTHS.get(match.group(1).upper())
        compact = re.sub(r"[ -]", "", match.group(0))
        if length is None or len(compact) < length:
            continue
        seen, end = 0, match.start()
        for index in range(match.start(), match.end()):
            if text[index] not in " -":
                seen += 1
            if seen == length:
                end = index + 1
                break
        spans.append((match.start(), end))
    return spans


def mask(text: str) -> str:
    """`text` with every IBAN-shaped run replaced by `MASK`."""
    for start, end in reversed(iban_spans(text)):
        text = text[:start] + MASK + text[end:]
    return text


def has_bank_details(value: Any) -> bool:
    """IBAN-shaped text anywhere in `value` (a string, or a list or dict of them)."""
    if isinstance(value, str):
        return bool(iban_spans(value))
    if isinstance(value, dict):
        return any(has_bank_details(v) for v in value.values())
    if isinstance(value, list | tuple):
        return any(has_bank_details(v) for v in value)
    return False


def fraud_signals(*texts: str) -> list[str]:
    """The fraud signals of a message's subject and body: `bank_details_change`, or none."""
    joined = unicodedata.normalize("NFC", "\n".join(texts))
    return [BANK_DETAILS_CHANGE] if _BANK_CHANGE.search(joined) else []


def file_name(name: str) -> str:
    """An attachment's name as the document library takes it: unsafe characters replaced, bounded."""
    cleaned = _UNSAFE_NAME.sub("_", unicodedata.normalize("NFC", name)).strip(" .")
    if not cleaned:
        return "attachment"
    if len(cleaned) <= MAX_NAME:
        return cleaned
    stem, dot, extension = cleaned.rpartition(".")
    if dot and 0 < len(extension) <= 10:
        return stem[: MAX_NAME - len(extension) - 1].rstrip(" .") + "." + extension
    return cleaned[:MAX_NAME].rstrip(" .")
