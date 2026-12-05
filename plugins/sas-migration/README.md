# sas-migration plugin

Migrate a SAS estate to Python/PySpark, program by program, with a proof of equivalence that the platform measures and
a person validates. Use case DA11. The agents never declare an equivalence: they write code, start runs and read what
the platform measured.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `sas-migration` 0.1.0; requires `software-delivery` ^1.4 and `data-compute` >=0.1.1; `org_connectors: {compute: mcp}` |
| Agents | [`agents/`](agents) | `sas-inventory` (reads the repository), `sas-converter` (the only one that writes code), `sas-runner` (starts runs, reads no result), `sas-analyst` (comparison report, or triage of a program the platform cannot run) |
| Skills | [`skills/`](skills) | `sas-to-pyspark` (semantic pitfalls), `sas-equivalence` (three phases, the reference, what a verdict does not say) |
| Template | [`templates/sas-migration`](templates/sas-migration/README.md) | two workflows: the inventory, and one conversion per program |
| Evals | [`evals/`](evals) | level 1 on each agent's instructions; live cases, among them a non-equivalent conversion that is caught and a program the platform cannot run |
| Tests | [`tests/`](tests) | the intake and wait scripts against the scripted fake of the platform (`plugins/data-compute/tests/fake_lacydon.py`); the template against the core |

Reused, not copied: the `compute` connector, the wait-step pattern and the fake of `data-compute`; `reviewer`,
`review-responder`, `ci-fixer` and the code skills of `software-delivery`.

## The connector

The agents and the job steps call the organisation's MCP connector named `compute`, and only these tools, which the
administrator opens one by one. The connector holds the credentials; none reaches the runner.

| Tool | Used by |
|:--|:--|
| `list_instance_types`, `list_runtimes`, `upload_code`, `create_job`, `run_job`, `cancel_run` | `sas-runner` (the only write tools; a held write is reported as held, never as a run) |
| `get_job`, `get_run` | the job steps (intake and wait), which read the job's definition back to detect a loosened tolerance or a different comparison |
| `get_run_logs`, `get_run_report`, `list_run_files`, `read_run_file`, `query_sql` | `sas-analyst` (reads only; the data stays on the platform) |

## Decisions

- **The verdict is measured, not said.** A `job` step reads the platform's own `compare` run and writes facts; the gate
  `evidence_facts` (`measured_only`) refuses anything but `run_ok`, `job_matches_request` and `equal` all true.
  The output is named `comparison`, because the core reserves `verdict`.
- **Open decision (Vincent's): the reference.** It is either the output of the original program run by graal-sas
  (`graal_sas`; the platform does not prove graal-sas identical to a real SAS) or the client's own SAS outputs
  (`client_outputs`, loaded by a person). It is a workflow field, **unset by default**: the lead picks it before any
  child opens, the intake refuses an unset value, and the report says which one was used.
- **A construct outside graal-sas fails the reference run** (exit 3, a named error). The conversion stops there and a
  person decides: supply the client's outputs, or drop the program.
- **A difference is repaired a bounded number of times** (3), then a person decides (tolerance with a note, or drop).
- **One program at a time**, validated by its owner; the merge waits for review, CI and the forge.

## Findings (what the platform's MCP does not give)

- No cost on `get_run`: the facts carry the duration, not money.
- The core's `workflow.schema.json` has no `tools` on a `job` actor although the model and ADR 0056 have it; the test
  removes it and an xfail marks the gap (as for `data-compute`).
- Nothing tells a run that is *held for approval* from a run that ran, except the connector's answer: handled by the
  `approval_pending` output and a gate, not by a platform field.

## Not proven

- No run against a live platform, and the `compare` job was never run on a real Spark: the fake plays the contract.
- The live cases of the evals were never run (level 1 and the structural checks are).
- Equivalence is on the frozen inputs and the tables listed, to the tolerance chosen; not beyond.

## Testing

```
cd <core checkout> && uv sync --frozen
TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/sas-migration/tests
```
