# SPDX-License-Identifier: Apache-2.0
"""A mirror for tests: the documented schema in sqlite (a schema `raw` attached in memory), and loading helpers."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from typing import Any

from tranibor_boondmanager.engines.postgres import MissingTable
from tranibor_boondmanager.engines.postgres_schema import TABLES, ddl
from tranibor_boondmanager.rows import normalise_item

SCHEMA = "raw"
#: simulator collection -> mirror table
SOURCES = {
    "resources": "boond_resources",
    "companies": "boond_companies",
    "projects": "boond_projects",
    "orders": "boond_orders",
    "invoices": "boond_invoices",
    "times": "boond_times",
    "times_reports": "boond_times_reports",
    "absences": "boond_absences",
    "expenses": "boond_expenses",
}


class SqliteExecutor:
    """The executor of the tests: `$1` parameters bind by name, a missing table is `MissingTable`."""

    def __init__(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(f"ATTACH DATABASE ':memory:' AS {SCHEMA}")
        self.queries: list[str] = []

    async def fetch(self, sql: str, args: Sequence[Any]) -> list[dict[str, Any]]:
        self.queries.append(sql)
        assert not sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "DROP", "CREATE", "ALTER"))
        try:
            cursor = self.connection.execute(sql, {str(i + 1): v for i, v in enumerate(args)})
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):
                raise MissingTable(str(error)) from None
            raise
        return [dict(row) for row in cursor.fetchall()]

    async def columns(self, schema: str, table: str) -> set[str]:
        return {row[1] for row in self.connection.execute(f'PRAGMA {schema}.table_info("{table}")')}

    async def aclose(self) -> None:
        self.connection.close()


def create_mirror(skip: Iterable[str] = (), without: dict[str, set[str]] | None = None) -> SqliteExecutor:
    """The documented tables, empty; `skip` leaves tables out, `without` leaves columns out of a table."""
    executor = SqliteExecutor()
    for statement in ddl(SCHEMA, "sqlite"):
        table = statement.split('"."')[1].split('"')[0]
        if table in set(skip):
            continue
        dropped = (without or {}).get(table, set())
        if dropped:
            columns = ", ".join(f'"{c}" TEXT' for c, _ in TABLES[table] if c not in dropped)
            statement = f'CREATE TABLE "{SCHEMA}"."{table}" ({columns})'
        executor.connection.execute(statement)
    return executor


def load(executor: SqliteExecutor, collection: str, items: Iterable[dict[str, Any]], **extra: Any) -> None:
    """Insert API items as mirror rows: the documented columns of the table, plus `extra` columns (a test's own)."""
    table = SOURCES[collection]
    have = [row[1] for row in executor.connection.execute(f'PRAGMA {SCHEMA}.table_info("{table}")')]
    for item in items:
        row = normalise_item(item)
        row.update(extra)
        row.setdefault("has_attachment", False)
        names = [c for c in have if c in row]
        values = [int(v) if isinstance(v, bool) else v for v in (row[c] for c in names)]
        marks = ", ".join("?" for _ in names)
        columns = ", ".join(f'"{c}"' for c in names)
        executor.connection.execute(f'INSERT INTO "{SCHEMA}"."{table}" ({columns}) VALUES ({marks})', values)


def load_dataset(executor: SqliteExecutor, dataset: dict[str, Any]) -> None:
    for collection in SOURCES:
        load(executor, collection, dataset[collection])
