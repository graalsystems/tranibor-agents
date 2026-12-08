---
name: sas-equivalence
description: How equivalence between a SAS program and its conversion is measured and what a report may say about it - the reference (graal-sas output or the client's own outputs), the comparison job's verdict, the tolerance, and what the measure does not prove. Use it when starting a run of the migration, writing the comparison report or reading a verdict.
---

<!-- SPDX-License-Identifier: Apache-2.0 -->

# Equivalence is measured, never declared

## The three runs

| Phase | What runs | Where the result is |
|:--|:--|:--|
| `reference` | the original SAS program, as written, by the platform (job type `sas`, the graal-sas interpreter, no SAS licence) on the frozen inputs | the table the program writes (`reference_table`) |
| `candidate` | the conversion (job type `python` or `spark`) on the same frozen inputs | `candidate_table` |
| `compare` | the platform's comparison job: counts, sums, minima and maxima per column (with a declared tolerance), rows present on one side only or different, by key | the run's results: `equal`, `left_rows`, `right_rows`, `only_left`, `only_right`, `different`, `columns_mismatch` |

Only the comparison job's `equal` is a verdict. A step that **waits** for the run reads it from the platform
and records it as a measured fact; nobody writes it. An agent never writes "equivalent", "identical" or "the
same" about its own work: it quotes the platform's words.

## The reference is a decision

Two references are supported, and the work item's field `reference_source` says which; it has **no default**:

- `graal_sas`: the output of the original program run by graal-sas. It proves the conversion agrees with
  **graal-sas**, whose output is not shown to be identical to a real SAS's (its conformance corpus is the
  vendor's own, and the subset of SAS it runs is published and bounded).
- `client_outputs`: the outputs the client's own SAS produced on the same frozen inputs, loaded by a person
  (`reference_table`). It proves the conversion agrees with the client's SAS, as far as the frozen inputs go.

A report says which one it was, in those words. A program that graal-sas cannot run (a construct outside its
published list fails the run with exit code 3 and a named `ERROR`; an error in the program is exit code 2) has
no `graal_sas` reference: only a person may then supply `client_outputs`, and the report says so.

## What a verdict does not say

- It holds for the **frozen inputs** and the compared columns, not for other data.
- The tolerance is a person's decision, written in the work item; a tolerance above 0 is named in the report.
- Without keys, differing rows are counted as a multiset, not matched.
- The comparison job has not been run on a real Spark cluster in the project's evidence: say it as long as the
  run's own report does not show otherwise.
- Equality of the outputs says nothing about timing, cost or code quality, and the owner validates the program.
