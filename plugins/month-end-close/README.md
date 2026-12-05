# month-end-close plugin

Month-end reconciliation and close (use case DA13 of the data + agentic catalogue). Each month a work item asks the
data platform to run a reconciliation job (invoices against ledger entries and bank lines), waits for it without a
model, reads the table of exceptions, opens **one child work item per exception above a materiality threshold**, and
lets a person accept the close only once every exception has an answer.

**The platform only computes. Every decision is taken here, once.** Nothing is approved on the data platform and in
Tranibor (no double validation): the reconciliation job is run by a job step, the decision on an exception is its
child's, the decision on the close is the parent's last task. Direction is Tranibor to the platform by MCP only.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `month-end-close` 0.1.0, core `>=0.30.2,<1.0.0`, `requires.org_connectors: {compute: mcp}` |
| Agent | [`agents/exception-explainer.yaml`](agents/exception-explainer.yaml) | drafts the explanation and a proposed entry (text) for one exception; no tool |
| Skill | [`skills/month-end-reconciliation`](skills/month-end-reconciliation/SKILL.md) | the four classes, a cause is a hypothesis, an entry is text |
| Template | [`templates/month-end-close`](templates/month-end-close/README.md) | two workflows: `month-end-close` (the month) and `reconciliation-exception` (one exception) |
| Evals | [`evals/`](evals) | level 1 on the agent's instructions; two live cases |
| Tests | [`tests/`](tests) | the three job scripts against the fake platform; the workflows against the core's contracts and engine |

It runs no server and brings no connector procedure: the organisation's MCP connector is named `compute`, as for
[`data-compute`](../data-compute/README.md), and [`data-compute-lacydon`](../data-compute-lacydon/README.md) connects
Lacydon as that connector.

## The flow

```
month (work item) -> start (job: run_job) -> wait (job: get_run) --succeeded--> read (job: read_run_file)
                                                     \--failed/cancelled--> a person: run again, or drop
read --exceptions above the threshold--> fan-out: one child each --(all answered)--> settled -> a person accepts the close
     \--none--------------------------------------------------------------------------^

child: draft (agent) -> the owner answers (reminder at 48 h) --96 h, no answer, or "not mine"--> the close manager answers
```

| Step | Who | What happens |
|:--|:--|:--|
| start | job `starter` | calls `run_job` **once** on the reconciliation job (`reconciliation_job_id`, owned by the data team, never created here) with `parameters: ["period=<YYYY-MM>"]`. Writes `compute_run`. Never retried: a failure, or a run the platform **holds for its own approval**, goes to a person |
| wait | job `waiter` | the `compute-offload` wait, verbatim (a test holds it identical): polls `get_run`, no model. A run that ends `failed` or `cancelled` is a result, not a crash: a person decides to run again or drop |
| read | job `reader` | reads the run's file `exceptions.csv` (`read_run_file`), keeps the exceptions whose **absolute amount is at or above `materiality_threshold`**, counts and totals those below (no task), writes `exceptions` and the measured facts. It **fails rather than drop an exception silently**: a file cut at 1 MiB, in several currencies, with a repeated id or an unreadable amount |
| fan-out | the platform (`spawn`) | one `reconciliation-exception` child per retained exception, largest first, at most 100; the rest is named in `exceptions.left_out` |
| child | agent, then a person | `exception-explainer` drafts; the owner answers `justified`, `to_regularise` or `contested` and says why. Reminded once after 48 h; with no answer after 96 h (or if they send it back) it goes to the close manager. There is no way to drop it |
| close | a person (`close-managers`) | the only decision on the close, attested; the join has waited for every child; the task asks to name `left_out`, each `to_regularise` and each `contested` |

The exceptions file is the contract with the reconciliation job: a CSV with the columns `exception_id`, `class`
(`amount_mismatch`, `missing_in_ledger`, `missing_in_invoices`, `duplicate`), `counterparty`, `reference`, a signed
`amount`, `currency`, `age_days`, and optionally `owner` (an e-mail, copied to the child). The job also receives
`period=YYYY-MM` as its only parameter. **Documents never travel**: a child holds the reference, the counterparty, the
amount and the age, not the invoice or the ledger line.

## Connector: open exactly these tools

Declare the connector `compute` as `data-compute-lacydon`'s procedure says, then open only:

| Tool | Access | Who | Why |
|:--|:--|:--|:--|
| `run_job` | write | job `starter` | start the reconciliation, once |
| `get_run` | read | job `waiter` | poll it |
| `read_run_file` | read | job `reader` | read the exceptions file |

Not `create_job` (the data team owns the job), not `cancel_run`, not `query_sql`, and never a tool that decides a step
of the platform's own workflows. In Lacydon's agent policy, **do not list `createRunForJob` in `approval_operations`**
for this project: a run the platform holds for its approval has run nothing, the work item says so and goes to a
person, and nothing here approves it there (a second decision on the same thing is the use case's explicit exclusion).

## Known core limits and findings

Checked against core 0.30.2 (the version CI pins) and Lacydon `origin/main`; see the pull request for the list.

- **`min_succeeded` is a constant**, not "all". The join waits for every child, but the number of successes it needs
  cannot follow the number of exceptions. The guarantee that the close needs every answer is structural: a child has
  one terminal state, `answered`, and no route to drop it. An administrator who cancels a child by hand closes it
  in another state: the closing person sees the states in the work item's children.
- **`escalate_to` on a human actor is validated and read by nothing at run time.** The escalation is the platform's
  timeout: one reminder at `sla_hours`, then, at `timeout_hours` (3 x the SLA by default), the state
  `defaults.from_any_agent_state.on_timeout`. The actor keeps `escalate_to: managers` for the reader of the file.
  `on_timeout` also applies to a timeout of an agent step of the child.
- **A task cannot be addressed to the person the file names.** A human actor's `user` is fixed in the workflow, so the
  `owner` column of the exceptions file is copied to the child's fields but the task goes to the group
  `account-owners`. Routing one exception to one person needs a per-item assignee in the core.
- **The job step's `tools` are not in `workflow.schema.json`** (see `data-compute`): the tests validate the workflows
  against the schema without them.
- **Lacydon has no tool to write a table or to list the exceptions beyond a file.** The reader uses `read_run_file`
  (at most 1 MiB, from the first byte, no offset). `query_sql` pages 1000 rows, but a service identity may not use it
  until Lacydon's F5.12. A reconciliation that writes more than 1 MiB of exceptions needs a tool to read by pages;
  until then the reader refuses a cut file.
- **The reconciliation job itself does not exist** on the platform yet (a Spark job to write: the `compare` type
  compares two versions of one dataset, it does not reconcile invoices with entries).
- **`run_job` offers an `idempotency_key`.** A stable key per work item and attempt would make the start retryable;
  the job step does not know its work item's key today, so the start is never retried.

## Not proven

Nothing ran against a real Lacydon or a real Tranibor deployment: the jobs are played against a scripted fake
(`data-compute/tests/fake_lacydon.py`, whose answer shapes follow Lacydon's tool definitions, not a live server), the
workflows against the core's validator and engine, not its orchestrator. In particular not played: that the broker lets
a job step call a **write** tool of a connector without a Tranibor approval (it may propose a governed action
instead, in which case `run_job` returns no run and the step fails, with nothing started), a run's `parameters`
format as the real Spark job reads it, the platform-side durations, the reminder and the escalation in a real
orchestrator, and the live evals.

## Testing

```sh
tranibor plugin validate plugins/month-end-close --profiles-from plugins
cd <core checkout> && uv sync --frozen
TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/month-end-close/tests
```

The tests load `plugins/data-compute/tests/fake_lacydon.py`, extended here with the scenes `reconcile`,
`reconcile_none` and `reconcile_failure`, a seeded job, `run_job`'s `parameters`, a run's files and `read_run_file`'s
real answer shape (`size_bytes`, `truncated`, `content`).
