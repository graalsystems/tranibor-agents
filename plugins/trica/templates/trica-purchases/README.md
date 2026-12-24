# Template `trica-purchases`

A project for the purchase tickets of a trica service desk. Two workflows, one per step of a ticket:

| Workflow | Phase | States |
|:--|:--|:--|
| `desk-purchase-review` | `created` | `received` → `noted`; `needs_human` → `abandoned` |
| `desk-purchase-handoff` | `approved` | `received` → `noted`; `needs_human` → `abandoned` |

No step approves, rejects or sends anything: approvals are decided by people in trica. The human step only takes
a run that failed or asked a question out of the queue (group `desk-team`).

The work items are opened by the HTTP trigger of the plugin's procedure (`connector.mcp.trica`), which the
project owner declares once the project exists.
