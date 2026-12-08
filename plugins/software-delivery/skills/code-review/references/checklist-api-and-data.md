<!-- SPDX-License-Identifier: Apache-2.0 -->

# API and data checklist

Public contracts and stored data outlive the code that writes them. A defect here is paid by every client
and every row, so read these files line by line.

## Compatibility of a public contract

A contract is anything another party reads: an HTTP API, a message or event, a file format, a CLI's output,
a library's public functions, a database read by another service.

| Change | Breaks existing clients? |
|:--|:--|
| a response field removed or renamed | yes |
| a field's type, unit or format changed (string to number, seconds to milliseconds, date format) | yes |
| a request field becomes required, or a new required field | yes |
| a validation tightened (shorter maximum, narrower enum) | yes, for the requests that passed before |
| a status code or error shape changed | yes, for clients that branch on it |
| a new value in an enum the client switches on | often: strict clients fail on the unknown value |
| a default changed | silently: same request, different result |
| a new optional request field, a new response field | no, for tolerant readers |

A breaking change needs a new version, a deprecation window with both shapes served, or proof that no
client depends on it. Also check that the API's schema or documentation (OpenAPI, the published types, the
changelog) moved with the code.

## HTTP semantics

- `GET` and `HEAD` change nothing. `PUT` and `DELETE` are idempotent. A `POST` that creates something and
  can be retried by a client needs an idempotency key or a natural unique key.
- Status codes say what happened: 400 for a malformed request, 401 for no identity, 403 for no permission,
  404 when the caller may not know it exists, 409 for a conflict, 422 for a valid but refused request.
- A list endpoint is paginated, with a maximum page size and a **stable order** (a unique tie-breaker); an
  offset over a changing set skips or repeats rows, a cursor does not.
- Input is validated at the edge (types, sizes, formats), and the error says which field and why.
- Dates are exchanged in ISO 8601 with a time zone (UTC by default); money as an integer of minor units or a
  decimal string with its currency, never a float.

## Messages and events

- The schema can evolve: consumers ignore unknown fields; producers never reuse a field name with a new meaning.
- Delivery is at least once: consumers are idempotent (a processed-message key, an upsert).
- An event published inside a transaction that may still roll back is a lie; publish after commit or use an
  outbox table.
- Ordering is guaranteed only within a partition or key, if at all.

## Migrations

- **Reversible**, or the review states why not and how to recover.
- **Expand, migrate, contract**: a column is added before the code writes it, and dropped only after no
  deployed version reads it. A rename is an add, a copy and a later drop. During a rolling deployment the
  old and new code run together against the new schema.
- **Locks on large tables**: adding a column with a volatile default, changing a type, adding a `NOT NULL`
  constraint that scans the table, or creating an index without the database's online option can lock writes
  for minutes. On PostgreSQL: `CREATE INDEX CONCURRENTLY` (outside a transaction), add a constraint
  `NOT VALID` then validate it.
- **Backfills** run in batches, are restartable and do not hold one long transaction.
- The migration matches the model: generated migrations miss renames (seen as drop and add, losing data),
  server defaults and some index changes; read the generated file.
- A data migration that depends on application code breaks when that code changes later; copy what it needs.

## Transactions and integrity

- The boundary is right: everything that must succeed together is in one transaction, and nothing slow
  (an HTTP call, a message to an outside system) runs inside it.
- Invariants the business depends on are enforced by the database (unique, foreign key, check, not null),
  not only by the application: two concurrent requests both pass an application check.
- A read-modify-write on a row that others update uses a lock (`SELECT … FOR UPDATE`), an optimistic version
  column or an atomic update (`SET n = n + 1`).
- Deletion: cascades are intended; a soft delete is filtered everywhere the row is read; a hard delete of
  personal data covers backups and copies when the rules require it.

## Queries

- Every query that reads data a caller owns filters by the caller's tenant or scope.
- A new filter, join or sort on a large table has an index; check the plan when in doubt.
- No unbounded result: a `LIMIT`, or a streamed or paginated read.
- Raw SQL is parameterised (see the security checklist).
- `NULL` semantics: `col = NULL` is never true; `NOT IN` with a `NULL` in the list returns nothing.

## Multi-tenancy

When the system serves several tenants, a new table, cache key, file path, queue, metric label or search
index carries the tenant; a background job sets the tenant context before it reads; a test proves that one
tenant cannot read another's data through the new path.
