<!-- SPDX-License-Identifier: Apache-2.0 -->

# Severity rubric

Three classes, decided by **consequence and evidence**, not by how much you dislike the code. The verdict
follows mechanically: one `blocking` remark means `request_changes`.

## blocking

The change must not merge as it is. Use it when you can state the evidence:

- a defect: an input, a sequence or a state for which the code gives a wrong result, loses or corrupts data,
  crashes, or hangs;
- an exploitable vulnerability: an input that crosses a trust boundary and reaches a sink, or a caller who
  gets something they are not allowed;
- a broken contract: a public API, message, schema or file format changed incompatibly without a version or
  a migration path;
- a migration that loses data, cannot be rolled back with no plan, or locks a large table during traffic;
- an acceptance criterion that does not hold, or has no test;
- a test deleted, skipped or weakened without explanation; a secret committed.

| Example | Why blocking |
|:--|:--|
| `orders/service.py:88 — refund() accepts an amount larger than the payment (no check against payment.amount); a refund of 150 on a 100 payment succeeds — refuse it with a 422 and add a test` | wrong result with money, stated input |
| `api/routes/documents.ts:41 — getDocument loads by id without checking the caller's organisation; any user can read another tenant's document by changing the id — filter by organisation in the query and add a test with a second tenant` | exploitable, stated path |
| `migrations/0042.sql:3 — drops column legacy_status while the current release still reads it (models/order.py:57); the rolling deployment will fail — drop it in a later release` | breaks the running version |
| `tests/test_billing.py — test_invoice_rounding deleted with no explanation — restore it or say why it is wrong` | lost evidence |

## to fix

Should change before merge, but nothing breaks today, or the defect needs an unlikely condition:

- missing handling of an error that is rare but plausible (a timeout with no retry, a missing log of a failure);
- a weakness without a present exploit (a broad permission, a dependency pinned loosely, a secret-like value
  in a test that looks real);
- a missing test of a boundary or failure path that is not an acceptance criterion;
- a maintainability problem that will cause defects soon: duplicated logic that must stay in sync, a
  misleading name on a public function, a comment that contradicts the code;
- a performance problem with a stated size that will matter soon (N+1 on a list that grows per tenant);
- documentation or changelog not updated for a visible change.

| Example | Why to fix |
|:--|:--|
| `clients/payments.py:23 — httpx call without a timeout override; the default five seconds is longer than the endpoint's own timeout — pass timeout=2.0` | no defect today, a real risk |
| `services/report.go:112 — err from rows.Close() ignored — check rows.Err() after the loop` | silent failure in a rare case |
| `README.md — the new REPORT_LIMIT setting is not documented — add it to the configuration table` | visible change undocumented |

## suggestion

Take it or leave it; the author may decline without a reason. Style the linter does not enforce, an
alternative design that is not clearly better, a naming preference, a small simplification. Group several
small ones in one line rather than one remark each. Never hold a merge for a suggestion, and never reclassify
one as `to fix` because the author declined it.

## Deciding when unsure

- **Can you state the evidence?** If yes, the class follows from the consequence. If not, write a
  **question** ("can `items` be empty here? if so, line 40 divides by zero") and classify it by what it
  would be if the answer is the bad one, but say it is a question.
- **Cost of being wrong**: on data, security, money, deletion and public contracts, ask for the test that
  settles the doubt and keep it `blocking` until it exists. Elsewhere, prefer `to fix` with the question.
- **Pre-existing problems**: a defect the diff did not introduce and does not make worse is not a remark on
  this change; mention it once under "outside this change" so it can be filed separately. If the diff makes
  it reachable or worse, it is a remark like any other.
- **Conventions**: a breach of a rule the organisation wrote down (knowledge base, `AGENTS.md`, linter
  configuration) is at least `to fix`, citing the rule. A convention nobody wrote down is a `suggestion`.
- **Do not inflate**: ten `blocking` remarks of which eight are style teach the author to ignore the class.
