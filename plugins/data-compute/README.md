# data-compute plugin

Offload a long computation (minutes to hours) from a Tranibor workflow to a data platform, and bring the result back
to the work item. This plugin holds what does not depend on the platform; [`data-compute-lacydon`](../data-compute-lacydon/README.md)
connects Lacydon (the open-source core of the graal Data Platform) to it.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `data-compute` 0.1.2, core `>=0.30.2,<1.0.0`, `requires.org_connectors: {compute: mcp}` |
| Agents | [`agents/data-compute.yaml`](agents/data-compute.yaml), [`agents/data-compute-analyst.yaml`](agents/data-compute-analyst.yaml) | the submitter (sizes, submits, says if the platform holds the run) and the analyst (report or triage, reads only) |
| Skill | [`skills/compute-offload`](skills/compute-offload/SKILL.md) | sizing against a budget, a held approval is not a run, submit once, the data stays |
| Template | [`templates/compute-offload`](templates/compute-offload/README.md) | the workflow: submit, wait (a job step), report or triage, a person decides |
| Evals | [`evals/`](evals) | level 1 on each agent's instructions; live cases, among them the reference demo |
| Tests | [`tests/`](tests) | the wait script against a scripted fake of the platform; the template against the core's contracts |

## The flow

```
request -> submit (agent) --held?--> approval_pending -> a person approves on the platform -> replay (agent)
                 \--> wait (job step, polls get_run) --succeeded--> report (agent) -> a person accepts
                                                     \--failed/cancelled--> triage (agent) -> a person: run again or drop
```

- **submit** reads the request (`question`, `project_id`, `budget_usd`, `max_hours`), lists the instance types and
  runtimes, refuses to submit what it cannot show fits the budget, creates and starts the job, and writes
  `compute_run` (`job_id`, `run_id`, `instance_type`, `runtime`, `submitted_at`, `approval_pending`, and the held
  call when there is one). When the platform answers *pending approval*, **nothing ran**: the output says so
  (`approval_pending: true`, with the approval id and the exact call), the work item waits for the person who
  approves on the platform, and the same call is replayed with the approval id. A gate refuses a `compute_run`
  that claims a run it has no id for.
- **wait** is a `job` step (ADR 0056): no model, no gateway key, so hours of waiting cost nothing in tokens. It polls
  `get_run`, writes `.tranibor/job.json` with measured facts (`run_status`, `platform_status`, `duration_s` from the
  platform's own timestamps, `wait_s`, `polls`, the ids) and the output `run_status`.
- **report** reads `get_run_report`, the output files and, for aggregates only, `query_sql`; writes the markdown report
  (answer, method and assumptions, the run, limits) and links to the run. **The data stays on the platform.**
- **triage** (any run that did not succeed) reads the log and the report, names one likely cause and what to change.
  A person decides whether a new run, which spends the budget again, is worth it.

### The wait step, and why it is `python3 -c`

The format lets a job step ship its code three ways: the runner image's own tools, a **job image** the operator maps
(`TRANIBOR_JOB_IMAGES`, as `investment-research` does for `tranibor-quant`), or a short program in the argv. A job image
means building, publishing and mapping an image for fifty lines of polling; the runner image carries `python3`. So the
script is the argv of the actor: `python3 -c <script> <deadline_s> <first_interval_s> <max_interval_s> <connector>`,
standard library only, under the contract's 4096 characters per argv item, with no shell line (an argv is never a shell
line). The cost is that the code lives in a YAML string: `tests/test_wait_script.py` plays that very text, so it cannot
drift from what is tested. If it grows past the bound, move it to a job image.

How it reaches the platform: through the internal API's tool broker, `POST $TRANIBOR_API_URL/runs/$TRANIBOR_RUN_ID/tools/compute__get_run`
with `Authorization: Bearer $TRANIBOR_RUN_TOKEN`. The token is the run's own, short-lived, and the broker resolves the
connector's credential on the platform side: **no secret in the runner**. The actor declares
`tools: [{connector: compute, tools: [get_run]}]`, the only way out of the sandbox, and a call is metered and recorded
like an agent's.

Behaviour, each case played by a test:

| Case | Result |
|:--|:--|
| the run ends: `complete` / `completed` / `succeeded`, `failed` / `error`, or `cancelled` / `killed` / `skipped` | **exit 0**, `run_status` `succeeded`, `failed` or `cancelled`, the platform's own word kept in the fact `platform_status` (a Lacydon run that ended well is `complete`). A finished run is a result: a non-zero exit would drop the outputs and the workflow could not branch on it |
| the run does not end before the deadline (`28200` s, under the step's 480 minutes) | exit 3, no verdict claimed; the step goes back to `submitted` (twice), then to a person |
| the platform fails or blinks | polling goes on; 8 failures in a row exit 4 |
| the broker refuses the tool (closed, or not named by the step), or the token is wrong | exit 4 at once |
| no `compute_run`, or one without a `run_id` | exit 2, no call made |
| run again | it only polls again. It never creates a job nor a run, so a retry is free |

Interval: 5 s, doubling to 120 s. The longest wait a step can have is 7 h 50 min (`max_hours` in the request is at most 7).

### Cost

`get_run` has no money in it today, so the facts carry the run's duration (`duration_s`), not its cost. The submit agent
records a worst-case cost it computed from the instance type's price; the report states the run's time and says the
money is not read from the platform.

## The connector contract

The agents and the job call the organisation's **MCP connector named `compute`** (capability `mcp`), and only these
tools, which the administrator opens one by one:

| Tool | Access | Who | Why |
|:--|:--|:--|:--|
| `list_instance_types`, `list_runtimes` | read | submit | sizing |
| `get_job`, `get_run` | read | submit; `get_run` also the wait job | confirm a run, poll it |
| `get_run_logs`, `get_run_report`, `list_run_files`, `read_run_file`, `query_sql` | read | analyst | the result |
| `create_job`, `run_job` | write | submit | start the computation |
| `cancel_run` | write, destructive | submit | stop a run it started that breaks the budget, nothing else |

Nothing else is open: in particular no tool that decides a human approval of the platform's own workflows. A platform
other than Lacydon can serve the same connector if it offers these tools with the same shapes (a run is
`{status, created, updated}`; a held write answers `pending_approval` with an `approval_id`). There is no profile (ADR 0224)
for it: a profile is proven against a server a plugin runs, and this plugin runs none.

## Known core limits (core 0.30.2, still true on `main`)

- **`workflow.schema.json` rejects a job step's `tools`.** `$defs/jobActor` has `additionalProperties: false` and no
  `tools`, while the core's model (`JobTools`), ADR 0056 and `tranibor workflow validate` accept it. Validating this
  workflow, or `investment-research`'s `campaign`, against the JSON schema fails with
  `Additional properties are not allowed ('tools' was unexpected)`. `tranibor plugin validate` and
  `tranibor workflow validate` pass. `tests/test_template.py` checks the workflow against the schema without the
  `tools`, and holds a strict `xfail` on the full one, which turns red when the core fixes it.
- **No matrix case.** The core's eval matrix plays a case against a server the plugin runs, on that server's fake
  (`plugin:<plugin>/<server>`). This plugin runs none, so it ships level-1 evals and live cases only.

## Testing

```sh
tranibor plugin validate plugins/data-compute && tranibor plugin pack plugins/data-compute -o /tmp/data-compute.tar.gz
cd <core checkout> && uv sync --frozen
TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/data-compute/tests
```

`tests/fake_lacydon.py` is a scriptable fake of the platform's MCP server and of the internal API's broker in front of
it, in four scenes: `success`, `failure`, `approval_required` (writes are held until replayed with the approval id and
the same arguments) and `slow` (a run that stays running for many polls). Run it as a connector of a test deployment to
play the live eval cases; it serves `/mcp` and, for the wait script, `/internal/runs/<id>/tools/<connector>__<tool>`.

## Reference case

> What would a +3 % price change do to 2027 revenue by region?

A Monte-Carlo (10 000 draws, a price elasticity sampled per product and region) over three years of transactions, on a
large CPU instance or a GPU one for a heavier model. Request fields: `question` (the sentence above and the table it
reads), `project_id`, `budget_usd` 40, `max_hours` 3. The submit agent lists the instance types, takes the cheapest one
whose worst case (`price_per_minute` times its instances times 180 minutes) is under 40 USD, creates a `bash` job whose lines run the simulation and
write `summary.csv` (region, 2027 revenue, 5th and 95th percentiles), starts it, and outputs `compute_run`. The wait
step polls. The analyst reads `summary.csv` and writes the answer by region with the spread, the assumptions and the
run's ids. It is the live eval case `price-change-monte-carlo`. The Ray runtime is not offered by Lacydon's MCP
`create_job` today (its job types are listed in the platform's tool description): the demo runs as a `bash` job; a
GPU run uses a `pytorch` job with `gpu`, on an instance type that carries a card.
