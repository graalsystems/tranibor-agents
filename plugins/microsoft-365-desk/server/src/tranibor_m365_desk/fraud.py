# SPDX-License-Identifier: Apache-2.0
"""The fraud rule of a finance mailbox: a message that asks to change bank details is a fraud risk.

A mail that says "our IBAN has changed, pay the next invoice to this account" is the classic payment
fraud. The rule is the organisation's red line (never processed, never forwarded automatically), so it is
decided HERE, in the server, on the message itself, and not left to the agent: every action that would
act on the message (`reply`, `forward`, `classify_attachments`) re-reads it and refuses a flagged one with
the typed error `fraud_risk`, whatever an agent or an approval says. A person handles it.

What is read: the subject, the body as plain text and the NAMES of the attachments (`new-RIB.pdf`). Never
the content of an attachment. The text is folded first (accents, case, width, zero-width characters) so
that `Nouveau R.I.B` or `n​ew iban` written to slip past a filter is read as it looks.

A message is flagged when a **bank term** (IBAN, RIB, BIC/SWIFT, "bank details", "coordonnées bancaires",
"rekeningnummer"… or a string shaped like an IBAN) and a **change** (a verb of change: changed, updated,
replaced, "no longer", "désormais"…, or an adjective of newness right before the bank term: "new IBAN",
"nouveau RIB") are within `WINDOW` characters of each other. A supplier invoice that only prints its IBAN
is not flagged; "please use the new IBAN" is. The rule errs towards a person looking at a message: a false
positive costs a glance, a false negative a wire to a criminal. English, French and Dutch (Belgium) are
read; another language is not, and says so in `TRACKER_PROFILE.md`/the README.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass

#: How far apart (characters, after folding) a bank term and a change may be and still belong together.
WINDOW = 160

REASON = "asks to change bank details (IBAN, RIB, account number)"

# Everything below is matched on FOLDED text: lower case, no accent, ASCII punctuation, one space.
_BANK = (
    r"iban|bban|rib|bic|swift|"
    r"bank(?:ing)? (?:details|detail|information|info|account|coordinates|data)|"
    r"(?:payment|remittance) (?:details|information|instructions)|"
    r"account (?:number|details)|sort code|routing number|"
    r"coordonnees (?:bancaires?|de paiement)|references? bancaires?|compte bancaire|domiciliation bancaire|"
    r"releve d identite bancaire|numero de compte|coordonnees de virement|"
    r"bankgegevens|bankrekening(?:nummer)?|rekeningnummer|betaalgegevens"
)
#: A string shaped like an IBAN: a country code, two digits, then 4-character groups (spaces optional).
_IBAN_SHAPE = r"[a-z]{2}\d{2}(?: ?[a-z0-9]{4}){2,7}(?: ?[a-z0-9]{1,4})?"
_BANK_RE = re.compile(rf"(?<![a-z0-9])(?:{_BANK})(?![a-z0-9])")
_IBAN_RE = re.compile(rf"(?<![a-z0-9])(?:{_IBAN_SHAPE})(?![a-z0-9])")

#: A verb or phrase of change, on its own.
_CHANGE = (
    r"chang\w*|modif\w*|updat\w*|replac\w*|switch\w*|amend\w*|"
    r"no longer|from now on|with immediate effect|with effect from|effective immediately|instead of|"
    r"mise a jour|mettre a jour|mis a jour|remplac\w*|desormais|dorenavant|a compter d\w*|ne plus|ne sont plus|"
    r"ne doit plus|au lieu d\w*|"
    r"wijzig\w*|gewijzigd|vervang\w*|voortaan|niet meer|in plaats van|"
    r"closed (?:our|the) (?:bank )?account|ferme (?:notre|le) compte"
)
_CHANGE_RE = re.compile(rf"(?<![a-z0-9])(?:{_CHANGE})(?![a-z0-9])")
#: Newness right before a bank term: "new IBAN", "our new bank details", "nouveau RIB", "nieuw rekeningnummer".
_NEW = r"new|nouvel|nouveau|nouvelle|nouveaux|nouvelles|nieuw\w*|updated|former|previous|old|ancien\w*|oud\w*"
_NEW_BANK_RE = re.compile(rf"(?<![a-z0-9])(?:{_NEW}) (?:[a-z0-9']+ ){{0,3}}(?:{_BANK}|{_IBAN_SHAPE})(?![a-z0-9])")

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"))
_NOT_WORD = re.compile(r"[^a-z0-9]+")
_SPACES = re.compile(r"\s+")
_NOT_ACRONYM = re.compile(r"[. ]")
#: The acronyms, spelled with dots or spaces between their letters: `r.i.b.`, `R I B`, `i b a n`.
_SPELLED = re.compile(
    r"(?<![a-z0-9])(?:"
    + "|".join(r"[. ]{1,2}".join(word) for word in ("iban", "rib", "bic", "swift"))
    + r")(?![a-z0-9])"
)


@dataclass(frozen=True, slots=True)
class Assessment:
    flagged: bool
    #: Why, as a fixed sentence of this server's: never a quotation of the message.
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {"flagged": self.flagged, "reasons": list(self.reasons)}


CLEAR = Assessment(False)


def fold(text: str) -> str:
    """The text as it looks: no zero-width character, no accent, lower case, punctuation read as a space.
    An acronym spelled letter by letter (`R.I.B.`, `i b a n`) is read as the word it spells."""
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()
    text = _SPELLED.sub(lambda m: _NOT_ACRONYM.sub("", m.group(0)), text)
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", text)).strip()


def _near(first: list[re.Match[str]], second: list[re.Match[str]]) -> bool:
    """Whether a match of `first` starts within `WINDOW` characters of one of `second` (linear: a long body of
    padding and a thousand matches cost no more than they weigh)."""
    starts = sorted(m.start() for m in second)
    return any(
        (i := bisect_left(starts, m.start() - WINDOW)) < len(starts) and starts[i] <= m.start() + WINDOW for m in first
    )


def assess(subject: str, body: str, attachment_names: tuple[str, ...] = ()) -> Assessment:
    """Whether the message asks to change bank details."""
    folded = fold("\n".join((subject, body, *attachment_names)))
    banks = [*_BANK_RE.finditer(folded), *_IBAN_RE.finditer(folded)]
    if not banks:
        return CLEAR
    if _NEW_BANK_RE.search(folded) or _near(banks, list(_CHANGE_RE.finditer(folded))):
        return Assessment(True, (REASON,))
    return CLEAR
