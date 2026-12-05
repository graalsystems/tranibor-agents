# compute-offload — a long computation run on a data platform, waited on by a job, reported by an agent

One workflow, `compute-offload`, for a team that wants a computation too long for an agent's turn (minutes to hours)
run on its data platform, with a budget, and its result brought back to the work item.

| Step | Who | What happens | Leaves on failure or refusal |
|:--|:--|:--|:--|
| request | — | a work item says what to compute and gives `project_id`, `budget_usd` and `max_hours` | — |
| submit | agent `data-compute` | sizes the run inside the budget, creates and starts the job, writes `compute_run` and `approval_pending` | a person (`needs_human`): never retried, a retry could start the computation twice |
| held | the platform's approver | when the platform holds the run for an approval, nothing ran; the work item waits, a person approves on the platform and confirms, the same call is replayed | **reject** → dropped |
| wait | `job` step | polls `get_run` with backoff and no model; writes `run_status` and measured facts | back to the wait twice (it only polls again), then a person |
| report | agent `data-compute-analyst` | a succeeded run: figures, method and assumptions, the run and a link; the data stays on the platform | the report is written again |
| accept | people of `compute-owners` | read the report and accept | **reject** → the report is written again from the same run: nothing is recomputed |
| triage | agent `data-compute-analyst` | a failed or cancelled run: what happened, the likely cause, what to change | — |
| decide | people of `compute-owners` | run again (a NEW run, the budget spent again) or drop | **reject** → dropped |

Things to know:

- **The template names one connector, `compute`** (an organisation MCP connector, capability `mcp`), and no vendor.
  [`data-compute-lacydon`](../../../data-compute-lacydon/README.md) documents connecting Lacydon as that connector.
- **A held approval is not a run.** The agent's output and the workflow both say it: `approval_pending: true` takes the
  work item to a waiting state.
- **A finished run that failed is a result**, not a crash of the wait step: the step exits 0 with `run_status: failed`,
  and the workflow routes to the triage.
- **The workflow has no tracker**: create the work item by hand (or from your own trigger) with the inputs.
- It is checked against the core's contracts and the wait script is played against a fake, not yet played on a deployment
  with a live platform. The `tools` of the wait step are not in the core's JSON schema (see the plugin's README).
