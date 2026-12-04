<!-- SPDX-License-Identifier: Apache-2.0 -->

# Review output template

Write the review in this shape (Markdown). Omit an empty section rather than writing "none", except
**Not reviewed**, which is always present. Keep it short: the remarks carry the value, not the summary.

```markdown
## Verdict: request_changes

<One or two sentences: what the change does, and the reason for the verdict (the blocking remarks in
a few words, or "nothing blocking").>

## Acceptance criteria

| Criterion | Holds | Evidence |
|:--|:--|:--|
| <criterion 1, as the specification states it> | yes | `src/…:42`, test `test_…` |
| <criterion 2> | no | <what fails, or "no test"> |

## Blocking

1. `path:line` — <what is wrong, with the evidence: the input, the caller, the line it contradicts>
   — <what to do: the smallest change, and the test to add>

## To fix

1. `path:line` — <what is wrong> — <what to do>

## Suggestions

- `path:line` — <proposal>

## Questions

- `path:line` — <what you could not determine, and what it would mean if the answer is the bad one>

## Good

<One line on what is done well, when something is.>

## Scope

- Reviewed in depth: <files or areas>
- Read quickly: <files or areas, and why>
- Checks run: <the commands you ran and their result, or "none run">

## Not reviewed

<What you did not read or could not judge, and why (generated code, a service outside the repository,
the deployed configuration). "Nothing" only if you read every changed line.>

## Outside this change

<Pre-existing problems noticed on the way, worth filing separately; not part of the verdict.>
```

## Rules for the content

- Each remark stands alone: someone reading only that line knows where, what and what to do.
- Quote the code or the value when it makes the remark unambiguous; keep quotes to a line or two.
- One problem per remark. Several occurrences of the same problem: one remark listing the locations.
- The verdict line and the classes agree: `approve` with a blocking remark, or `request_changes` with none, is
  a contradiction.
- Name the conventions you applied when a remark rests on one (the knowledge base file, the section of
  `AGENTS.md`).
- No praise padding, no restating the diff, no generic advice that is not tied to a line.

## A short example

```markdown
## Verdict: request_changes

Adds refunds to the orders API. One blocking defect: a refund can exceed the payment.

## Acceptance criteria

| Criterion | Holds | Evidence |
|:--|:--|:--|
| A refund cannot exceed the amount paid | no | no check in `refund()`, no test |
| A refund is recorded once even if the request is retried | yes | unique key on `refund_requests.idempotency_key`, `test_retried_refund_is_recorded_once` |

## Blocking

1. `orders/service.py:88` — `refund()` never compares `amount` with `payment.amount`; a refund of 150 on a
   100 payment succeeds — refuse it with a 422 and add `test_refund_over_the_paid_amount_is_refused`.

## To fix

1. `clients/payments.py:23` — the provider call has no timeout; a slow provider holds the request worker —
   pass `timeout=2.0`.

## Good

The idempotency key is enforced by a unique constraint, not an application check.

## Scope

- Reviewed in depth: `orders/`, `migrations/0042_refunds.sql`, `tests/test_refunds.py`
- Checks run: `pytest tests/test_refunds.py` (6 passed)

## Not reviewed

The payment provider's behaviour on partial refunds (outside the repository).
```
