---
name: code-review
description: How to review a diff thoroughly - scope it, walk the checklists the change calls for (correctness, security, tests, performance, API and data, operability, language pitfalls), rate each remark with a severity rubric and write the review the author can act on. Use it when reviewing a branch diff, and when answering a review remark by remark.
---

<!-- SPDX-License-Identifier: Apache-2.0 -->

# Reviewing a diff

Review the **diff** against the specification and its acceptance criteria, not the whole repository; read the
code around the diff only where the diff's behaviour depends on it. A review is a list of defects with their
evidence and a verdict, not a summary of the change.

This file is the method. The `references/` files hold the detail: open **only those the diff calls for**,
when you reach that step.

## The method

1. **Scope** the diff: the base it is compared with, the files by kind, what you will not review and why.
   See `references/scoping.md`.
2. **Read the specification, then the tests.** The tests say what the author believes the change does;
   compare that with what the specification asks. A criterion with no test is already a remark.
3. **Read the change**, one concern at a time, in the order of the checklist below. For each item, the
   reference to open when the diff touches it:

   | Pass | Look at | Open when the diff… |
   |:--|:--|:--|
   | 1. Correctness | each criterion, boundaries, errors, concurrency, retries, time | always: `references/checklist-correctness.md` |
   | 2. Security | trust boundaries, authorisation, secrets, injection, dependencies | handles input, identity, permissions, secrets, files, URLs, a dependency or a model: `references/checklist-security.md` |
   | 3. API and data | public contracts, migrations, transactions, compatibility | changes a route, a schema, a message, a migration, a query: `references/checklist-api-and-data.md` |
   | 4. Tests | they fail when the code is wrong | adds or changes behaviour (nearly always): `references/checklist-tests.md` |
   | 5. Performance | work per request, queries, memory, I/O | touches a loop over data, a query, a hot path, a page: `references/checklist-performance.md` |
   | 6. Operability | logs, errors, configuration, deployment, rollback | touches logging, configuration, a Dockerfile, a chart, a job, a migration: `references/checklist-operability.md` |
   | 7. Language | the traps of the language | always, for each language in the diff: `references/lang-python.md`, `lang-typescript.md`, `lang-java.md`, `lang-go.md` |
   | 8. Readability | names, one job per function, comments that say *why*, no dead or commented-out code | always (no reference) |
   | 9. Scope | nothing changed outside what the work item asks; no unrelated refactor | always (no reference) |

4. **Rate** each remark `blocking`, `to fix` or `suggestion` with `references/severity.md`.
5. **Write** the review in the shape of `references/output-template.md` and give the verdict:
   `request_changes` as soon as one remark is `blocking`, `approve` otherwise.

The organisation's conventions come first: when knowledge bases or an `AGENTS.md` state a rule for this
stack, check the diff against it and cite it. The checklists here are the floor, not a substitute.

## Wording a remark

`path:line — what is wrong — what to do`, with one class:

- **blocking**: a defect, a vulnerability, a broken contract, data loss, a missing test of a criterion.
- **to fix**: should change before merge, does not break anything today.
- **suggestion**: take it or leave it; never a reason to hold the merge.

State the **evidence**: the input that breaks it, the line it contradicts, the caller that now fails. Not a
taste. When you are unsure, say so and ask a question rather than assert; block on a doubt only when the
cost of being wrong is high (data, security, a public contract), and then ask for the test that settles it.
Do not rewrite the author's design in a remark; propose the smallest change. Say what is good in one line
when it is.

Say **not reviewed** for anything you could not read or run (generated code, a service outside the
repository, a file too large); never write "no issues" for what you did not examine.

## Answering a review

For each remark: fixed (say where) or declined (one sentence of reason). Every blocking remark gets an
answer. A fix may not widen the change: a refactor on the way needs its own review.
