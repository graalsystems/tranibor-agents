---
name: sas-to-pyspark
description: What a SAS program does that a Python or PySpark program does not do by default - missing values, fixed-length characters, dates, MERGE, FIRST. and LAST., RETAIN, rounding, sorting - and how to write the tests that catch each difference. Use it when converting a SAS program or repairing a conversion whose output the platform measured different.
---

<!-- SPDX-License-Identifier: Apache-2.0 -->

# Converting SAS to Python or PySpark

The conversion is judged by the platform comparing the two outputs, not by reading the code. These are the places
where code that looks the same gives another table. For each one, write a test on rows you build by hand.

## Missing values

| SAS | Python / PySpark | Test |
|:--|:--|:--|
| A numeric missing (`.`) is **smaller than every number** in a comparison: `if x < 0` is true for a missing `x`. | `NaN`/`None` compare false, or propagate. | a row with a missing number through every `if`, `where`, `min`, `max`, `sort` |
| A missing number in arithmetic gives a missing number. `SUM(a, b)` ignores missings, `a + b` does not. | `numpy`/`pandas` skip NaN in sums; `+` propagates. | `sum()` of a function versus `+` |
| A division by zero gives a missing number, not an error. | an exception (python), `null` (Spark SQL) or `inf`. | a zero denominator |
| A character missing is a blank string, not `null`. | `None` or `""` depending on the reader. | a blank and a `None` in a key |

## Characters

- A SAS character variable has a **fixed length** set at its first assignment and is padded with blanks;
  trailing blanks do not count in a comparison (`'a' = 'a  '` is true), they do in Python. Strip trailing
  blanks the way the program meant, and test keys with trailing blanks.
- A value longer than the length is **truncated** silently; Python keeps it. Reproduce the `LENGTH`.
- Sorting is by the session's collating sequence, usually ASCII bytes (upper case before lower case), not
  by locale.

## Dates and times

- A SAS date is a **number of days since 1960-01-01**, a datetime a number of seconds since that date.
  `date9.`, `yymmdd10.` and the like are only formats. Convert at the edge of the program and test the day of
  the epoch, a leap day and a month end.
- `INTCK` counts **boundaries crossed**, not elapsed intervals (`INTCK('month', '31jan', '01feb')` is 1). `INTNX`
  with an alignment (`'b'`, `'e'`, `'s'`). `YEARCUTOFF` decides how a two-digit year reads.

## Rounding and numbers

- `ROUND(x, .01)` rounds half **away from zero**; Python's `round` rounds half to even, and a binary float is
  not the decimal you read. Use `decimal` or an explicit half-up when a table of amounts must match to the cent.
- Numbers are 8-byte floats; sums over many rows depend on the order. A tolerance is a person's decision, never
  yours: when only the last digits differ, say so.
- A `PUT`/`INPUT` with a format converts and rounds; `BEST12.` is not `str(x)`.

## The DATA step

- `MERGE ... BY` is a **match merge**: with several rows on both sides of a key it combines them row by row,
  not as a cartesian join (a `JOIN` gives more rows). Without `BY` it is a side-by-side, one-to-one merge. Test
  a one-to-many and a many-to-many key.
- `FIRST.x` and `LAST.x` need the data **sorted by** the `BY` list (or `NOTSORTED`); the order of ties is the
  order of the input (a stable sort). `PROC SORT NODUPKEY` keeps the **first** row of a key in input order;
  `NODUP` removes only identical consecutive rows. In Spark, a window needs an explicit order, and the input
  order is not guaranteed unless you carry a row number.
- `RETAIN` and a **sum statement** (`total + x`) carry a value from one row to the next, and a sum statement
  treats a missing as zero. A variable not retained is reset to missing at the start of each iteration.
- `IF` (subsetting) versus `WHERE` (before the row is read), `DELETE`, `OUTPUT`: an explicit `OUTPUT` turns off
  the implicit one at the end of the step. A `SET` of several tables **concatenates**; with `BY` it interleaves.
- The `_N_` counter, `POINT=` and `END=` read rows in file order: carry a row number if the logic depends on it.
- A variable's type is fixed by its first use; a number written to a character variable goes through `BEST12.`.

## PROC SQL and macros

- SQL in SAS compares missing values as unknown differently from standard SQL in some places (a `GROUP BY` puts
  all missings together; `=` with a missing is false). Test a group of missings.
- `%LET` and macro variables are **text** substitution done before the code runs: resolve them, with their
  values for the frozen run, into parameters or constants; do not re-implement a macro language.
- `PROC MEANS`, `FREQ`, `TRANSPOSE`: check the defaults (a `MEANS` ignores missings, `FREQ` counts them only
  with `MISSING`, `TRANSPOSE` names columns `COL1…` unless `ID` is given).

## Writing the tests

1. A **golden row set** per construct: build the input by hand, write the output you derive from the SAS
   semantics above (not from running your code), assert equality of the whole table.
2. One test per row of the tables above that the program touches.
3. The tests run **here** with the repository's tooling; the platform's comparison on the frozen inputs is a
   different, later measure. Passing your tests does not make the conversion equivalent: say what they cover.
