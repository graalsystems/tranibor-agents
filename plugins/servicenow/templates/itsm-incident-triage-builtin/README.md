# itsm-incident-triage-builtin — ServiceNow incidents triaged under approval, on the core's tracker

The triage of [`itsm-incident-triage`](../itsm-incident-triage/README.md) for a project whose tracker is the
core's own ServiceNow tracker (core ADR 0228). Use it where the plugin's server does not run: on Docker
Compose, on a laptop, or on any install without the plugin servers' namespace (core ADR 0096).

| Step | Who | What happens | Leaves on failure or refusal |
|:--|:--|:--|:--|
| queue | — | an incident of the assignment groups becomes a work item (Business Rule to `POST /webhooks/servicenow`, or polling) | — |
| triage | agent `itsm-triager-builtin` | reads the work item (short description, description, fields, journal); writes `itsm_triage_markdown`; calls no tool | back to the queue, untouched |
| review | people of `service-desk` | settle the classification and the work note in the form | **reject** → back to the queue, untouched |
| apply | the platform | one governed action, `tracker.update` (core ADR 0232): category, impact, urgency, assignment group, then a work note; a person approves it | retried, then a person |
| done | — | — | — |

## What differs from `itsm-incident-triage`

- **No server, no organisation connector.** The project's tracker is `servicenow`, set up in the project
  like Jira: instance URL, OAuth client or integration user, assignment groups (the core's procedure
  `connector.tracker.servicenow`).
- **The agent sees the work item only.** No configuration item relations, no similar incidents, no
  knowledge articles: those are the server's governed tools. Its report says when they would have changed
  its proposal, and it never proposes a customer comment or a resolution.
- **The write-back goes through the project's tracker** (`tracker.update`): ServiceNow's updatable fields
  only, never `priority`, and a work note, never a comment the caller sees. Its policy is `approval`, so
  the apply step waits in Approvals for a person, after the review.

## Needs

Core 0.30.2 or later: the first core that declares `tracker.update` (graalsystems/tranibor#2449). An older
core refuses the apply step's action as an unknown effect.

`tests/test_builtin_triage.py` holds it to this: the tracker and no server, an agent with no tool, the apply
step rendered against the fields the core's tracker gives a work item, and the effect declared by the core
with the `approval` policy.
