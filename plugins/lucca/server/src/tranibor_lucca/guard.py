# SPDX-License-Identifier: Apache-2.0
"""The bank-detail floor of the `hr-admin` profile (PROFILE.md, "No salary, no bank detail, no medical detail").

Two floors, neither a detector:

- **In.** Before any tool runs, an argument NAMED like a bank detail (`iban`, `bic`, `swift`, `bank*`,
  `account_number`, `routing*`, `sort_code`, `bsb`, `payment_details`) and any argument TEXT shaped like an IBAN is
  `refused: ... bank detail`.
- **Out.** Everything a tool returns goes through `scrub`: a key named like a bank detail is dropped, and anything
  shaped like an IBAN inside a string is replaced by `[redacted]`. The mappers never copy a bank field in the first
  place (Lucca's user `iban`, `bic`, `rib` and `bankName` are never requested nor read); `scrub` is the second lock,
  for a label an employee typed.

A string that merely looks like an IBAN (a reference with two letters and two digits then 11 to 30 letters and digits,
in groups of four) is redacted too: a false positive costs a word, a miss costs a bank detail.
"""

from __future__ import annotations

import re
from typing import Any

from .errors import refused

REDACTED = "[redacted]"

#: A key named like a bank detail: the profile's list, and a name that merely contains one (`billing_iban`,
#: `supplier_bic`). Compared lower-cased with `-`, `_` and spaces removed; `bic`, `bsb` and `rib` only as a whole word
#: of the
#: name (`cubic` is not one).
BANK_NAME = re.compile(r"iban|swift|accountnumber|routing|sortcode|paymentdetails|^bank")
#: `rib` is the French bank-detail sheet, a field of Lucca's user.
BANK_WORD = re.compile(r"(^|[-_ ])(bic|bsb|rib)($|[-_ ])", re.IGNORECASE)
#: Two letters, two digits, then 11 to 30 letters and digits (compact or in groups of four, spaces optional).
IBAN_SHAPE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,3})?(?![A-Za-z0-9])"
)


def is_bank_name(name: str) -> bool:
    return BANK_NAME.search(re.sub(r"[-_ ]", "", name.lower())) is not None or BANK_WORD.search(name) is not None


def _long_enough(found: re.Match[str]) -> bool:
    """An IBAN has 15 to 34 letters and digits: a French VAT number (13) or a 14-character reference is not one."""
    return 15 <= len(found.group().replace(" ", "")) <= 34


def has_iban(text: str) -> bool:
    return any(_long_enough(found) for found in IBAN_SHAPE.finditer(text))


def redact(text: str) -> str:
    return IBAN_SHAPE.sub(lambda found: REDACTED if _long_enough(found) else found.group(), text)


def scrub(value: Any) -> Any:
    """A copy of `value` without a bank-named key and without an IBAN-shaped text."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if not (isinstance(k, str) and is_bank_name(k))}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return redact(value)
    return value


def refuse_bank_details(arguments: dict[str, Any]) -> None:
    """`refused: ... bank detail` for an argument named, or valued, like one. Raised before anything is read."""
    for name, value in arguments.items():
        if is_bank_name(name):
            raise refused(f"argument `{name}` is a bank detail: this server takes and returns none")
        if isinstance(value, str) and has_iban(value):
            raise refused(
                f"argument `{name}` holds text shaped like an IBAN: a bank detail, which this server never takes"
            )
