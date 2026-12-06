# SPDX-License-Identifier: Apache-2.0
"""The documented schema of the mirror the `postgres` engine reads (PROFILE.md, "The postgres engine").

A mirror is a PostgreSQL schema (default `raw`) in which each BoondManager collection is one table, loaded by a
pipeline that reads the REST API (for example dlt) in the row form of `rows.py`: `id` and `type`, every attribute
as a snake_case column, each relationship `<rel>` as `<rel>_id` and `<rel>_type`, a nested object flattened with
`__`. A table may hold more columns than listed here (the engine reads `SELECT *` and ignores the rest, bank
details included); it must hold at least these. The DDL below is the reference used by the tests and printed in
the documentation; a real mirror loaded by a pipeline has its own column types (dates may be `date` or `timestamptz`).
"""

from __future__ import annotations

#: table -> ((column, kind), ...), kind in text | int | float | bool
TABLES: dict[str, tuple[tuple[str, str], ...]] = {
    "boond_resources": (
        ("id", "text"),
        ("first_name", "text"),
        ("last_name", "text"),
        ("email1", "text"),
        ("title", "text"),
        ("type_of", "int"),
        ("state", "int"),
    ),
    "boond_companies": (("id", "text"), ("name", "text")),
    "boond_projects": (
        ("id", "text"),
        ("reference", "text"),
        ("title", "text"),
        ("start_date", "text"),
        ("end_date", "text"),
        ("currency", "int"),
        ("company_id", "text"),
        ("main_manager_id", "text"),
    ),
    "boond_orders": (
        ("id", "text"),
        ("number", "text"),
        ("reference", "text"),
        ("state", "int"),
        ("date", "text"),
        ("project_id", "text"),
        ("turnover_ordered_excluding_tax", "float"),
        ("turnover_invoiced_excluding_tax", "float"),
    ),
    "boond_invoices": (
        ("id", "text"),
        ("reference", "text"),
        ("state", "int"),
        ("date", "text"),
        ("start_date", "text"),
        ("end_date", "text"),
        ("expected_payment_date", "text"),
        ("currency", "int"),
        ("is_credit_note", "bool"),
        ("turnover_invoiced_excluding_tax", "float"),
        ("turnover_invoiced_including_tax", "float"),
        ("order_id", "text"),
    ),
    "boond_times": (
        ("id", "text"),
        ("start_date", "text"),
        ("duration", "float"),
        ("times_report_id", "text"),
        ("project_id", "text"),
        ("work_unit_type__activity_type", "text"),
    ),
    "boond_times_reports": (
        ("id", "text"),
        ("term", "text"),
        ("state", "text"),
        ("resource_id", "text"),
    ),
    "boond_absences": (
        ("id", "text"),
        ("start_date", "text"),
        ("end_date", "text"),
        ("duration", "float"),
        ("title", "text"),
        ("work_unit_type__name", "text"),
        ("absences_report__state", "text"),
        ("absences_report__resource__id", "text"),
        ("absences_report__resource__first_name", "text"),
        ("absences_report__resource__last_name", "text"),
    ),
    "boond_expenses": (
        ("id", "text"),
        ("start_date", "text"),
        ("reinvoiced", "bool"),
        ("amount_including_tax", "float"),
        ("tax", "float"),
        ("title", "text"),
        ("currency", "int"),
        ("expense_type__name", "text"),
        ("expenses_report__id", "text"),
        ("expenses_report__state", "text"),
        ("expenses_report__resource__id", "text"),
        ("expenses_report__resource__first_name", "text"),
        ("expenses_report__resource__last_name", "text"),
        ("project__id", "text"),
        ("has_attachment", "bool"),
    ),
}

_POSTGRES = {"text": "text", "int": "integer", "float": "double precision", "bool": "boolean"}
_SQLITE = {"text": "TEXT", "int": "INTEGER", "float": "REAL", "bool": "INTEGER"}


def ddl(schema: str = "raw", dialect: str = "postgres") -> list[str]:
    """`CREATE TABLE` statements of the reference schema."""
    kinds = _POSTGRES if dialect == "postgres" else _SQLITE
    statements = []
    for table, columns in TABLES.items():
        body = ", ".join(f'"{name}" {kinds[kind]}' for name, kind in columns)
        statements.append(f'CREATE TABLE "{schema}"."{table}" ({body})')
    return statements
