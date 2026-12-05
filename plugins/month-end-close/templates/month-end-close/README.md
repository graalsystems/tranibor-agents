# month-end-close — the reconciliation of a month, a task per exception, the close accepted by a person

Two workflows. `month-end-close` is the month; `reconciliation-exception` is one exception, opened by the first one's fan-out.

| Step | Who | What happens | Leaves on failure or refusal |
|:--|:--|:--|:--|
| request | — | `period` (YYYY-MM), `reconciliation_job_id`, `materiality_threshold`, optionally `exceptions_file` | — |
| start | job | `run_job` once with `period=<period>` | a person (`needs_human`): never retried; a run the platform holds is not a run |
| wait | job | polls `get_run`, no model | back to the wait twice, then a person |
| read | job | keeps the exceptions at or above the threshold, counts the others | once more, then a person |
| failed run | people of `close-managers` | run again (a new run) or drop | **reject** → dropped |
| fan-out | the platform | one child per retained exception (at most 100) | a person |
| child: draft | agent `exception-explainer` | explanation and proposed entry, as text | the owner is asked without a draft |
| child: answer | people of `account-owners` | `justified`, `to_regularise` or `contested`, with the reason; reminded at 48 h | 96 h with no answer, or **reject** → `close-managers` |
| child: escalated | people of `close-managers` | the same answer | stays escalated until answered |
| close | people of `close-managers` | accept the close, naming what was left out | stays open |

Things to know:

- **No double validation.** The data platform computes; it approves nothing for this close. The workflows hold no governed
  action, no approval of a platform step, and no write in the accounting system: `to_regularise` says an entry is
  needed, which is made in the accounting system, outside this platform.
- **The threshold is an input** of the month's work item, recorded with it, compared to the absolute amount (one currency per file).
- **No schedule is installed.** To open the month automatically, add a project schedule on `month-end-close` with the three required fields.
- **The groups** `close-managers` and `account-owners` are the identity provider's: a person named in the exceptions
  file's `owner` column is copied to the child's fields, they do not address it.
- See the plugin's [README](../../README.md) for the connector's tools, the findings and what is not proven.
