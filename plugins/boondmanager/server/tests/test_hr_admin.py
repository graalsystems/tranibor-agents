# SPDX-License-Identifier: Apache-2.0
"""The HR half of the server on its fake: what the pure functions decide, and the typed errors of the profile."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_boondmanager import hr
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.profile import clean_output, overlaps, redact

from .conftest import Mcp


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Prime sur lettre d'objectifs", "bonus"),
        ("Prime de vacances", "bonus"),
        ("Variable", "bonus"),
        ("13e mois/prime de fin d'année", "bonus"),
        ("Acompte sur prime", "bonus_advance"),
        ("Avance sur variable", "bonus_advance"),
        ("Titre Restaurant / Indemnité repas", "allowance"),
        ("Abonnement transport / pass navigo - 90,80€", "allowance"),
        ("Forfait télétravail", "allowance"),
        ("Health Insurance", "allowance"),
        ("Frais forfaitaires", "flat_fee"),
        ("Heures supplémentaires", "overtime"),
        ("Composante inconnue", "other"),
        (None, "other"),
    ],
)
def test_an_advantage_type_is_classified_by_its_name_and_what_is_unknown_is_other(name: Any, kind: str) -> None:
    assert hr.classify(name, {}) == kind


def test_the_administrators_map_beats_the_words_and_ignores_case_and_spaces() -> None:
    mapped = {hr.normalise_name("  PRIME   exceptionnelle "): "other"}
    assert hr.classify("Prime Exceptionnelle", mapped) == "other"
    assert hr.classify("Prime exceptionnelle", {}) == "bonus"


def test_a_map_of_kinds_that_do_not_exist_is_refused_at_start() -> None:
    env = {"BOOND_FAKE": "1", "TRANIBOR_SERVER_TOKEN": "t"}
    assert Settings.from_env({**env, "BOOND_PAY_KINDS": '{"Prime": "bonus"}'}).pay_kinds == {"prime": "bonus"}
    for bad in ('{"Prime": "salary"}', "[1]", "not json", '{"Prime": 3}'):
        with pytest.raises(ValueError, match="BOOND_PAY_KINDS"):
            Settings.from_env({**env, "BOOND_PAY_KINDS": bad})


def _span(start: str, end: str | None) -> dict[str, str | None]:
    return {"start": start, "end": end}


def test_consecutive_contracts_are_one_employment_and_a_gap_is_two() -> None:
    assert hr.employments([_span("2021-09-14", None), _span("2020-09-14", "2021-09-13")]) == [("2020-09-14", None)]
    assert hr.employments([_span("2022-03-01", "2024-02-29"), _span("2024-06-03", None)]) == [
        ("2022-03-01", "2024-02-29"),
        ("2024-06-03", None),
    ]
    assert hr.employments([_span("2022-01-01", "2022-12-31"), _span("2022-06-01", "2023-06-30")]) == [
        ("2022-01-01", "2023-06-30")
    ]  # overlapping contracts: one employment, ending when the last one does
    assert hr.employments([_span("2022-01-01", None), _span("2023-01-01", "2023-12-31")]) == [("2022-01-01", None)]


def test_an_advantage_keeps_five_fields_and_a_contract_two() -> None:
    advantage = hr.advantage_fields(
        {
            "id": 5,
            "attributes": {
                "advantageType": {"reference": 3, "name": "Prime"},
                "date": "2026-11-02",
                "quantity": 1,
                "costPaid": 10,
                "currency": 0,
                "canReadAdvantage": True,
                "exchangeRate": 1.0,
            },
            "relationships": {"contract": {"data": {"id": "9"}}},
        }
    )
    assert set(advantage) == {"id", "type_name", "date", "quantity", "cost_paid", "currency"}
    span = hr.contract_span({"attributes": {"startDate": "2020-01-01", "endDate": "", "monthlySalary": 1}})
    assert span == {"start": "2020-01-01", "end": None}
    assert hr.contract_span({"attributes": {"startDate": ""}}) is None


def test_the_output_lock_redacts_an_iban_drops_a_bank_key_and_refuses_a_pay_key() -> None:
    assert redact("Refund FR76 3000 6000 0112 3456 7890 189 now") == "Refund [redacted] now"
    assert redact("VAT FR12345678901") == "VAT FR12345678901"  # 13 characters: not an IBAN
    assert clean_output({"label": "a", "bank_name": "x", "rows": [{"iban": "y", "n": 1}]}) == {
        "label": "a",
        "rows": [{"n": 1}],
    }
    for leaked in ("monthly_salary", "gross_amount", "chargeFactor", "hourly_rate", "contract_average_daily_cost"):
        with pytest.raises(Exception, match="never carries pay"):
            clean_output({"person": {leaked: 1}})


def test_the_overlap_of_an_absence_with_a_range() -> None:
    from datetime import date

    assert overlaps("2026-11-23", "2026-11-27", date(2026, 11, 25), date(2026, 11, 30))
    assert overlaps("2026-11-23", "", date(2026, 11, 23), date(2026, 11, 23))  # no end date: a single day
    assert not overlaps("2026-11-23", "2026-11-27", date(2026, 11, 28), None)
    assert not overlaps("2026-11-23", "2026-11-27", None, date(2026, 11, 22))


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("list_pay_variables", {}, "1 validation error for list_pay_variablesArguments"),
        ("list_pay_variables", {"period": "2026-13"}, "refused: period must be a month YYYY-MM"),
        ("list_pay_variables", {"period": "2026-11", "kind": "salary"}, "refused: kind must be one of"),
        ("list_pay_variables", {"period": "2026-11", "state": "paid"}, "refused: state must be one of"),
        ("list_pay_variables", {"period": "2026-11", "limit": 0}, "refused: limit must be between 1 and 100"),
        ("list_movements", {"kind": "transfer"}, "refused: kind must be one of"),
        ("list_movements", {"from": "2026-12-01", "to": "2026-11-01"}, "refused: from is after to"),
        ("list_movements", {"cursor": "nope"}, "refused: bad_cursor"),
        ("list_absences", {"email": "not an address"}, "refused: email is not an address"),
        ("list_leave_balances", {"kind": "sick"}, "refused: kind must be one of"),
        ("list_leave_balances", {"surprise": 1}, "refused: list_leave_balances takes no argument surprise"),
    ],
)
async def test_the_typed_errors_of_the_hr_profile(
    tool: str, arguments: dict[str, Any], expected: str, mcp: Mcp
) -> None:
    assert (await mcp.error(tool, **arguments)).startswith(expected)
