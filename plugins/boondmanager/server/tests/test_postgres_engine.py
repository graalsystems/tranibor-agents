# SPDX-License-Identifier: Apache-2.0
"""The `postgres` reading engine on a mirror loaded from the BoondManager simulator.

The mirror is the documented schema (`engines/postgres_schema.py`) in sqlite, loaded through `rows.normalise_item`
from the simulator's dataset, so every answer is checked against data whose shapes are the vendor's. A second
test asks the `api` engine the same questions of the same simulator and requires the same answers. A third runs
the same reads on a real PostgreSQL when `BOOND_TEST_PG_DSN` is set.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest

from tranibor_boondmanager.engines.postgres import PostgresReader
from tranibor_boondmanager.errors import BackendError, NotFound, NotSupported
from tranibor_boondmanager.profile import decode_cursor

from .pg_fixtures import SqliteExecutor, create_mirror, load, load_dataset

mock = pytest.importorskip("boondmanager_mock", reason="the BoondManager simulator is not installed")

TODAY = date(2026, 12, 6)


def validate(tool: str, value: Any) -> None:
    try:
        from .profile_schema import validate_output
    except ImportError:
        return
    validate_output(tool, value)


@pytest.fixture
def dataset() -> dict[str, Any]:
    mock.state.reset()
    return mock.state.dataset  # type: ignore[no-any-return]


@pytest.fixture
def executor(dataset: dict[str, Any]) -> SqliteExecutor:
    mirror = create_mirror()
    load_dataset(mirror, dataset)
    return mirror


@pytest.fixture
def reader(executor: SqliteExecutor) -> PostgresReader:
    return PostgresReader(executor, today=lambda: TODAY)


ALL = {"limit": 100, "offset": 0}


async def test_people(reader: PostgresReader) -> None:
    page = await reader.list_people(name=None, email=None, status=None, kind=None, **ALL)
    assert page.total == 34 and page.next_cursor is None
    validate("list_people", {"people": page.items, "total": page.total, "next_cursor": None})
    names = [p["name"].casefold() for p in page.items]
    assert names == sorted(names)
    first = page.items[0]
    one = await reader.list_people(name=first["name"][2:6].upper(), email=None, status=None, kind=None, **ALL)
    assert first in one.items
    by_email = await reader.list_people(name=None, email=first["email"].upper(), status=None, kind=None, **ALL)
    assert by_email.items == [first]
    employees = await reader.list_people(name=None, email=None, status=None, kind="employee", **ALL)
    freelances = await reader.list_people(name=None, email=None, status=None, kind="freelance", **ALL)
    assert employees.total + freelances.total <= 34 and freelances.total > 0
    inactive = await reader.list_people(name=None, email=None, status="inactive", kind=None, **ALL)
    active = await reader.list_people(name=None, email=None, status="active", kind=None, **ALL)
    assert inactive.total + active.total == 34
    assert await reader.get_person(first["id"]) == first
    with pytest.raises(NotFound):
        await reader.get_person("999999")


async def test_paging_and_cursors(reader: PostgresReader) -> None:
    pages, seen, offset = 0, [], 0
    while True:
        page = await reader.list_people(name=None, email=None, status=None, kind=None, limit=10, offset=offset)
        seen += [p["id"] for p in page.items]
        pages += 1
        if page.next_cursor is None:
            break
        offset = decode_cursor(page.next_cursor)
    assert pages == 4 and len(seen) == len(set(seen)) == 34


async def test_projects(reader: PostgresReader) -> None:
    page = await reader.list_projects(client_id=None, status=None, person_id=None, name=None, **ALL)
    assert page.total == 12
    validate("list_projects", {"projects": page.items, "total": page.total, "next_cursor": None})
    project = page.items[0]
    assert project["client_name"] and project["client_id"]
    assert await reader.get_project(project["id"]) == project
    of_client = await reader.list_projects(
        client_id=project["client_id"], status=None, person_id=None, name=None, **ALL
    )
    assert project in of_client.items and all(p["client_id"] == project["client_id"] for p in of_client.items)
    active = await reader.list_projects(client_id=None, status="active", person_id=None, name=None, **ALL)
    closed = await reader.list_projects(client_id=None, status="closed", person_id=None, name=None, **ALL)
    assert active.total + closed.total == 12
    staffed = await reader.list_projects(client_id=None, status=None, person_id="7", name=None, **ALL)
    assert 0 < staffed.total < 12
    by_name = await reader.list_projects(
        client_id=None, status=None, person_id=None, name=project["name"].lower(), **ALL
    )
    assert project in by_name.items
    with pytest.raises(NotFound):
        await reader.get_project("999999")


async def test_orders_remaining_is_computed_here(reader: PostgresReader, dataset: dict[str, Any]) -> None:
    page = await reader.list_orders(
        project_id=None, client_id=None, status=None, with_remaining_only=False, customer_po_reference=None, **ALL
    )
    assert page.total == 12
    validate("list_orders", {"orders": page.items, "total": page.total, "next_cursor": None})
    for order in page.items:
        source = next(o for o in dataset["orders"] if o["id"] == order["id"])["attributes"]
        assert float(order["remaining_amount"]) == pytest.approx(
            source["turnover_ordered_excluding_tax" if False else "turnoverOrderedExcludingTax"]
            - source["turnoverInvoicedExcludingTax"]
        )
    order = page.items[0]
    assert (await reader.get_order(order["id"])) == order
    po = await reader.list_orders(
        project_id=None,
        client_id=None,
        status=None,
        with_remaining_only=False,
        customer_po_reference=order["customer_po_reference"],
        **ALL,
    )
    assert order in po.items
    of_client = await reader.list_orders(
        project_id=None,
        client_id=order["client_id"],
        status="active",
        with_remaining_only=True,
        customer_po_reference=None,
        **ALL,
    )
    assert all(o["client_id"] == order["client_id"] and float(o["remaining_amount"]) > 0 for o in of_client.items)
    of_project = await reader.list_orders(
        project_id=order["project_id"],
        client_id=None,
        status=None,
        with_remaining_only=False,
        customer_po_reference=None,
        **ALL,
    )
    assert order in of_project.items
    with pytest.raises(NotFound):
        await reader.get_order("999999")


async def test_timesheets_with_days_and_lines(reader: PostgresReader) -> None:
    page = await reader.list_timesheets(month="2026-05", person_id=None, project_id=None, state=None, **ALL)
    assert page.total > 0 and {t["month"] for t in page.items} == {"2026-05"}
    validate("list_timesheets", {"timesheets": page.items, "total": page.total, "next_cursor": None})
    sheet = next(t for t in page.items if float(t["days_worked"]) > 0)
    detail = await reader.get_timesheet(sheet["id"])
    assert detail["lines"] and sum(
        float(line["days"]) for line in detail["lines"] if line["kind"] != "absence"
    ) == float(sheet["days_worked"])
    validate("get_timesheet", {"timesheet": detail})
    mine = await reader.list_timesheets(
        month="2026-05", person_id=sheet["person"]["id"], project_id=None, state=None, **ALL
    )
    assert sheet in mine.items
    validated = await reader.list_timesheets(month="2026-05", person_id=None, project_id=None, state="validated", **ALL)
    assert validated.items and all(t["state"] == "validated" for t in validated.items)
    project_id = detail["lines"][0].get("project_id")
    if project_id:
        on_project = await reader.list_timesheets(
            month="2026-05", person_id=None, project_id=project_id, state=None, **ALL
        )
        assert sheet in on_project.items
    with pytest.raises(NotFound):
        await reader.get_timesheet("999999")


async def test_deliveries_are_not_supported(reader: PostgresReader) -> None:
    with pytest.raises(NotSupported, match="missions"):
        await reader.list_deliveries(
            order_id=None, project_id=None, state=None, delivered_from=None, delivered_to=None, **ALL
        )


async def test_invoices_and_no_bank_detail_leaks(executor: SqliteExecutor, dataset: dict[str, Any]) -> None:
    mirror = create_mirror()
    mirror.connection.execute('ALTER TABLE raw.boond_invoices ADD COLUMN "bank_detail_iban" TEXT')
    mirror.connection.execute('ALTER TABLE raw.boond_invoices ADD COLUMN "bank_detail_bic" TEXT')
    load_dataset(mirror, dataset)
    mirror.connection.execute(
        "UPDATE raw.boond_invoices SET bank_detail_iban = 'FR7630006000011234567890189', bank_detail_bic = 'AGRIFRPP'"
    )
    reader = PostgresReader(mirror, today=lambda: TODAY)
    page = await reader.list_invoices(
        client_id=None, order_id=None, project_id=None, period=None, state=None, number=None, **ALL
    )
    assert page.total == 58
    validate("list_invoices", {"invoices": page.items, "total": page.total, "next_cursor": None})
    assert "FR7630006000011234567890189" not in repr(page.items) and "AGRIFRPP" not in repr(page.items)
    assert not [k for item in page.items for k in item if "bank" in k or "iban" in k]
    draft = next(i for i in page.items if i["state"] == "draft")
    assert "number" not in draft and "issue_date" not in draft
    paid = next(i for i in page.items if i["state"] == "paid")
    assert paid["number"].startswith("FAC-") and paid["issue_date"] and paid["due_date"]
    assert float(paid["total_incl_tax"]) - float(paid["total_excl_tax"]) == pytest.approx(float(paid["tax_amount"]))
    assert await reader.get_invoice(paid["id"]) == paid
    exact = await reader.list_invoices(
        client_id=None, order_id=None, project_id=None, period=None, state=None, number=paid["number"], **ALL
    )
    assert exact.items == [paid]
    by_order = await reader.list_invoices(
        client_id=None, order_id=paid["order_id"], project_id=None, period=None, state="paid", number=None, **ALL
    )
    assert paid in by_order.items
    by_period = await reader.list_invoices(
        client_id=paid["client_id"],
        order_id=None,
        project_id=paid["project_id"],
        period=paid["period"],
        state=None,
        number=None,
        **ALL,
    )
    assert paid in by_period.items and all(i["period"] == paid["period"] for i in by_period.items)
    cancelled = await reader.list_invoices(
        client_id=None, order_id=None, project_id=None, period=None, state="cancelled", number=None, **ALL
    )
    assert cancelled.total == 0
    credit = [i for i in page.items if i["total_excl_tax"].startswith("-")]
    assert credit  # the simulator's credit note keeps its sign
    with pytest.raises(NotFound):
        await reader.get_invoice("999999")


async def test_absences(reader: PostgresReader) -> None:
    page = await reader.list_absences(person_id=None, email=None, start=None, end=None, kind=None, state=None, **ALL)
    assert page.total == 54
    validate("list_absences", {"absences": page.items, "total": page.total, "next_cursor": None})
    first = page.items[0]
    mine = await reader.list_absences(
        person_id=first["person"]["id"], email=None, start=None, end=None, kind=None, state=None, **ALL
    )
    assert first in mine.items and all(a["person"]["id"] == first["person"]["id"] for a in mine.items)
    window = await reader.list_absences(
        person_id=None, email=None, start=date(2026, 8, 1), end=date(2026, 8, 31), kind=None, state=None, **ALL
    )
    assert window.items and all(a["start_date"] <= "2026-08-31" and a["end_date"] >= "2026-08-01" for a in window.items)
    # The work e-mail, the HR profile's join key, comes from the mirror's `boond_resources.email1`.
    assert all(a["person"].get("email") for a in page.items)
    who = first["person"]["email"].upper()
    by_email = await reader.list_absences(person_id=None, email=who, start=None, end=None, kind=None, state=None, **ALL)
    assert by_email.items and all(a["person"]["email"] == first["person"]["email"] for a in by_email.items)
    kinds = {a["kind"] for a in page.items}
    one_kind = next(iter(kinds))
    assert all(
        a["kind"] == one_kind
        for a in (
            await reader.list_absences(
                person_id=None, email=None, start=None, end=None, kind=one_kind, state=None, **ALL
            )
        ).items
    )
    approved = await reader.list_absences(
        person_id=None, email=None, start=None, end=None, kind=None, state="approved", **ALL
    )
    assert all(a["state"] == "approved" for a in approved.items)


async def test_expense_lines(reader: PostgresReader, executor: SqliteExecutor) -> None:
    executor.connection.execute("UPDATE raw.boond_expenses SET has_attachment = 1 WHERE id = '1'")
    page = await reader.list_expense_lines(
        person_id=None, report_id=None, project_id=None, state=None, start=None, end=None, rebillable=None, **ALL
    )
    assert page.total == 60
    validate("list_expense_lines", {"expense_lines": page.items, "total": page.total, "next_cursor": None})
    line = next(item for item in page.items if item["id"].endswith(":1"))
    assert line["has_receipt"] is True and line["id"] == f"{line['report_id']}:1"
    others = [item for item in page.items if item is not line]
    assert all(item["has_receipt"] is False for item in others)
    in_report = await reader.list_expense_lines(
        person_id=None,
        report_id=line["report_id"],
        project_id=None,
        state=None,
        start=None,
        end=None,
        rebillable=None,
        **ALL,
    )
    assert line in in_report.items and all(i["report_id"] == line["report_id"] for i in in_report.items)
    submitted = await reader.list_expense_lines(
        person_id=line["person"]["id"],
        report_id=None,
        project_id=None,
        state="submitted",
        start=None,
        end=None,
        rebillable=None,
        **ALL,
    )
    assert all(i["state"] == "submitted" for i in submitted.items)
    rebillable = await reader.list_expense_lines(
        person_id=None,
        report_id=None,
        project_id=None,
        state=None,
        start=date(2026, 5, 1),
        end=date(2026, 5, 31),
        rebillable=True,
        **ALL,
    )
    assert all(i["rebillable"] and i["date"].startswith("2026-05") for i in rebillable.items)


async def test_a_mirror_without_receipts_says_so(dataset: dict[str, Any]) -> None:
    mirror = create_mirror(without={"boond_expenses": {"has_attachment"}})
    load(mirror, "expenses", dataset["expenses"])
    reader = PostgresReader(mirror, today=lambda: TODAY)
    with pytest.raises(NotSupported, match="has_attachment"):
        await reader.list_expense_lines(
            person_id=None, report_id=None, project_id=None, state=None, start=None, end=None, rebillable=None, **ALL
        )


async def test_a_missing_table_is_a_backend_error_that_names_it(dataset: dict[str, Any]) -> None:
    mirror = create_mirror(skip={"boond_orders"})
    reader = PostgresReader(mirror, today=lambda: TODAY)
    with pytest.raises(BackendError, match=r"boond_orders.*The postgres engine"):
        await reader.get_order("1")


async def test_the_reader_only_selects_and_binds_values(reader: PostgresReader, executor: SqliteExecutor) -> None:
    await reader.list_people(
        name="x'; DROP TABLE raw.boond_resources; --", email="a' OR '1'='1", status=None, kind=None, **ALL
    )
    assert all(q.startswith("SELECT ") for q in executor.queries)
    assert not any("DROP" in q or "1'='1" in q for q in executor.queries)
    with pytest.raises(NotFound):
        await reader.get_person("1' OR '1'='1")


def test_a_schema_must_be_an_identifier(executor: SqliteExecutor) -> None:
    with pytest.raises(ValueError, match="identifier"):
        PostgresReader(executor, schema='raw"; DROP SCHEMA x; --')


async def test_a_wrong_dsn_is_unreachable_and_never_echoed() -> None:
    pytest.importorskip("asyncpg")
    from tranibor_boondmanager.engines.postgres import AsyncpgExecutor

    secret = "s3cr3t-password"
    reader = PostgresReader(AsyncpgExecutor(f"postgresql://user:{secret}@127.0.0.1:1/db"))
    with pytest.raises(BackendError, match="could not be reached") as caught:
        await reader.get_person("1")
    assert secret not in str(caught.value) and secret not in repr(caught.value.__cause__)


# ── the same answers as the `api` engine ────────────────────────────────────────────────────────────


async def test_the_two_engines_give_the_same_answers(reader: PostgresReader) -> None:
    pytest.importorskip("tranibor_boondmanager.engines.api", reason="the api engine is not there")
    import httpx
    from pydantic import SecretStr

    from tranibor_boondmanager.config import Settings
    from tranibor_boondmanager.counter import CallCounter
    from tranibor_boondmanager.engines.api import build_api_backends

    settings = Settings(
        read_engine="api",
        base_url="https://simulator.example/api",
        user_token=SecretStr("mock-user-token"),
        client_token=SecretStr("mock-client-token"),
        client_key=SecretStr("mock-client-key"),
        validator_resource_id=2,
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock.app), base_url="https://simulator.example/api")
    api_reader, _, client = build_api_backends(settings, CallCounter(1900), http=http)
    questions: list[tuple[str, dict[str, Any]]] = [
        ("list_people", {"name": None, "email": None, "status": None, "kind": None}),
        ("list_projects", {"client_id": None, "status": None, "person_id": None, "name": None}),
        (
            "list_orders",
            {
                "project_id": None,
                "client_id": None,
                "status": None,
                "with_remaining_only": False,
                "customer_po_reference": None,
            },
        ),
        ("list_timesheets", {"month": "2026-05", "person_id": None, "project_id": None, "state": None}),
        (
            "list_invoices",
            {"client_id": None, "order_id": None, "project_id": None, "period": None, "state": None, "number": None},
        ),
        ("list_absences", {"person_id": None, "email": None, "start": None, "end": None, "kind": None, "state": None}),
    ]

    def by_id(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(items, key=lambda i: str(i["id"]))

    for tool, filters in questions:
        ours = await getattr(reader, tool)(**filters, **ALL)
        theirs = await getattr(api_reader, tool)(**filters, **ALL)
        assert ours.total == theirs.total, tool
        assert by_id(ours.items) == by_id(theirs.items), tool
    await http.aclose()
    await client.aclose()


# ── a real PostgreSQL, when one is given ─────────────────────────────────────────────────────────────

PG_DSN = os.environ.get("BOOND_TEST_PG_DSN")


@pytest.mark.skipif(not PG_DSN, reason="BOOND_TEST_PG_DSN is not set")
async def test_on_a_real_postgres(dataset: dict[str, Any]) -> None:
    import asyncpg

    from tranibor_boondmanager.engines.postgres import AsyncpgExecutor
    from tranibor_boondmanager.engines.postgres_schema import TABLES, ddl
    from tranibor_boondmanager.rows import normalise_item

    from .pg_fixtures import SOURCES

    assert PG_DSN
    admin = await asyncpg.connect(PG_DSN)
    schema = "boond_engine_test"
    try:
        await admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE; CREATE SCHEMA "{schema}"')
        for statement in ddl(schema, "postgres"):
            await admin.execute(statement)
        for collection, table in SOURCES.items():
            names = [c for c, _ in TABLES[table]]
            for item in dataset[collection]:
                row = normalise_item(item)
                row.setdefault("has_attachment", False)
                present = [c for c in names if c in row]
                marks = ", ".join(f"${i + 1}" for i in range(len(present)))
                quoted = ", ".join(f'"{c}"' for c in present)
                await admin.execute(
                    f'INSERT INTO "{schema}"."{table}" ({quoted}) VALUES ({marks})',
                    *[row[c] for c in present],
                )
        executor = AsyncpgExecutor(PG_DSN)
        real = PostgresReader(executor, schema=schema, today=lambda: TODAY)
        sqlite_reader = PostgresReader(create_mirror(), today=lambda: TODAY)
        load_dataset(sqlite_reader.executor, dataset)  # type: ignore[arg-type]
        calls: list[tuple[str, dict[str, Any]]] = [
            ("list_people", {"name": None, "email": None, "status": None, "kind": None}),
            ("list_projects", {"client_id": None, "status": None, "person_id": "7", "name": None}),
            (
                "list_orders",
                {
                    "project_id": None,
                    "client_id": None,
                    "status": None,
                    "with_remaining_only": True,
                    "customer_po_reference": None,
                },
            ),
            ("list_timesheets", {"month": "2026-05", "person_id": None, "project_id": None, "state": None}),
            (
                "list_invoices",
                {
                    "client_id": None,
                    "order_id": None,
                    "project_id": None,
                    "period": None,
                    "state": "paid",
                    "number": None,
                },
            ),
            (
                "list_absences",
                {"person_id": None, "email": None, "start": date(2026, 8, 1), "end": None, "kind": None, "state": None},
            ),
            (
                "list_expense_lines",
                {
                    "person_id": None,
                    "report_id": None,
                    "project_id": None,
                    "state": None,
                    "start": None,
                    "end": None,
                    "rebillable": True,
                },
            ),
        ]
        for tool, filters in calls:
            ours: Callable[..., Awaitable[Any]] = getattr(real, tool)
            expected = await getattr(sqlite_reader, tool)(**filters, **ALL)
            actual = await ours(**filters, **ALL)
            assert actual.items == expected.items and actual.total == expected.total, tool
        with pytest.raises(BackendError):
            await PostgresReader(executor, schema="no_such_schema").get_order("1")
        write = pytest.raises(asyncpg.PostgresError)
        pool_writer = await asyncpg.connect(PG_DSN, server_settings={"default_transaction_read_only": "on"})
        with write:
            await pool_writer.execute(f'DELETE FROM "{schema}"."boond_orders"')
        await pool_writer.close()
        await executor.aclose()
    finally:
        await admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await admin.close()
