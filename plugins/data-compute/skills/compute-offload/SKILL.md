---
name: compute-offload
description: How to offload a long computation to a data platform safely — sizing against a budget, why a held approval is not a run, why a job is submitted once, and what a report may quote. Use when submitting a run, reading its result or triaging its failure.
---

# Offloading a long computation

## 1. Size against the budget, with the platform's own numbers

The cost of a run is bounded by the price of one instance per minute, times the instances the run starts (every
pod), times the minutes the run may last. Read the price and the size from the platform's list of instance types,
never from memory: `list_instance_types` gives `price_per_minute` (excluding VAT, in `price_currency`), the same
figure the platform's own cost cap estimates with, so a worst case computed from it is the one the platform checks.
When a type has no price (`price_per_minute: null`), prefer one that has; failing that, use a price the request
gives with its budget, naming where it came from; when neither gives one, say so and ask: a budget cannot be
checked against a number nobody has. A budget in another currency than the price is compared at a deliberately
high rate, stated as such.

Set the run's own timeout to the longest duration the request allows. A run that has no timeout is a run that
can spend the whole budget on a loop.

## 2. A write may be held: that is not a run

A platform with governance answers some writes with "a human must approve this" instead of doing them. Nothing
ran. The answer carries an approval id and says to repeat the same call, with the same arguments, plus that id,
once a person approved. So:

- never report a run that you did not get a run id for;
- keep the tool and the exact arguments of the held call: a replay with other arguments is refused;
- never look for another tool that does the same thing without approval.

## 3. Submit once

A computation is paid for each time it starts. Name the job after the work item so that a person finds it, create
it once, run it once. Give `create_job` and `run_job` an `idempotency_key` built from the work item key
(`tranibor-<key>-job`, `tranibor-<key>-run`) and `run_job` the work item key as `external_ref`: the same call again
returns the same job and the same run (checked against a real platform), and the run carries the work item's
reference. A retry that cannot tell whether the job exists replays the call with the same keys; it never changes
a key to "try again".

## 4. The data stays where it is

A report quotes the key figures, the assumptions and where the result lives (job id, run id, file names, the
platform's link). It does not copy a table of rows or a dataset out of the platform: whoever needs the data reads
it there, with their own rights. Aggregate on the platform (a SUM, a GROUP BY) rather than reading rows.

## 5. A figure is one you read

Every number in a report is one found in the run's own files, report or query result, with the place named.
Do not compute a figure the run did not produce, do not round more than the source, and say what the run did not
cover. A confident sentence with no figure behind it does not go in.

## 6. A refusal says why

A platform that refuses a write names the rule: an `AGENT_*` code and a reason (a job type or an
instance type the policy does not allow, a run over its cost cap, too many runs at once). Read it before anything
else. The same call with the same arguments gets the same refusal: never repeat it. Change what the reason names,
if the request still allows it, or stop and quote the code and the reason.

## 7. An empty list of runtimes is normal

`list_runtimes` lists custom runtime images. A `bash` or `python` job needs none, so an empty list is not a
blocker: the runtime of the run is its job type.

## 8. Reading a failure

Start from the end of the log. State the status and the last lines that matter, give one likely cause with its
evidence, label a guess as a guess, and say what to change in the request, the sizing or the code. Do not
propose to rerun by yourself: a new run spends the budget again.
