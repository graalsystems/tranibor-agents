# sas-migration template

Two workflows, shipped together.

**`sas-migration`** (parent): `t-inventory` (agent: one item per program and written table, at most 100, risk read
from the code) -> `t-confirm` (a lead of `migration_leads` reads the list and **must choose `reference_source`**) ->
`t-open` (one `sas-program-conversion` child per item; the parent is done when every child is `migrated`).

**`sas-program-conversion`** (one per program): intake -> original run on the platform (or the client's outputs,
loaded by a person) -> conversion by an agent (tests, scope and secrets gated) -> converted run -> `compare` run ->
review -> pull request -> report -> validation by the program's owner -> merge -> cutover by a person.

- Every run is a pair: an agent submits (it may be held for approval), a `job` step waits and reads, with no model.
- Entering `compared_equal` needs the measured facts `run_ok`, `job_matches_request`, `equal`.
- A difference goes back to the converter (3 attempts), then to a person. Any change to the code reruns the proof.
- A program the platform cannot run goes to a triage (cause named), then to a lead.

Inputs: see each workflow's `inputs`. `reference_source` has no default. Policy: `**/*.sas` is denied to every agent
(the original is the reference), delivery scope 20 files / 3000 lines.

Needs the organisation connector `compute` with the tools listed in the [plugin README](../../README.md#the-connector).
