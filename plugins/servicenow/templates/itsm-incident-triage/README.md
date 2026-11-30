# itsm-incident-triage — ServiceNow incidents triaged under approval

One workflow, `incident-triage`, for a service desk that wants an agent to prepare the triage of each
incident of its queue, and a person to decide what is written back.

| Step | Who | What happens | Leaves on failure or refusal |
|:--|:--|:--|:--|
| queue | — | an incident of the assignment groups becomes a work item (Business Rule, or polling) | — |
| triage | agent `itsm-triager` | reads the incident, journal, CI and relations, similar incidents and published articles; writes `itsm_triage_markdown`; any write it calls waits in Approvals | back to the queue, untouched |
| review | people of `service-desk` | decide the proposals in Approvals; settle the classification and the work note in the form | **reject** → back to the queue, untouched |
| apply | the platform | one governed action: `update_record` (category, impact, urgency, assignment group) then `add_work_note` | retried, then a person |
| done | — | — | — |

Things to know:

- **Nothing is written before a person decides.** The triager's own calls are governed actions; the apply
  step writes only what the review form holds. Priority is never written: ServiceNow computes it.
- **A customer comment or a resolution** is proposed only when a published knowledge article or a resolved
  incident gives the fix, and always waits for a person (`human_approval` in the server's descriptor).
- **A start rule opens the work items.** The core opens a plugin tracker's item, by the queue poll or a
  delivery, only when it carries `agent-ready` or matches one of the project's start rules (ADR 0113 of the
  core), and the server's incidents carry no label (`labels: []`). Without a rule the project polls the
  queue and opens nothing. The template ships this rule (`defaults.start_rules` of its manifest, core 0.29.2
  and later), and a project born of it takes it:

  ```yaml
  start_rules:
    - item_type: incident
      states: [New]
  ```

  Only the queue's new incidents then become work items, not the ones already In Progress or On Hold
  (seen on an operator's dev cluster, core 0.29.0, servicenow 0.2.8: the next poll opened exactly the new
  incident). A creation request that sets its own `config.start_rules` keeps them instead, and the rules can
  be changed afterwards in the project's settings, **Triggers** (`tests/test_template_start_rule.py`).
- **The incident's `sys_id`** is `fields.tracker.answers.sys_id`: the platform keeps what the server's tracker
  profile returns inside `fields.tracker` (`tests/test_incident_triage_apply.py`).

## What the template format cannot say yet

The project's tracker is the ServiceNow server of this same plugin (`implements: [tracker]`), read
through the core's `tracker/plugin` adapter (S43-07). `template.schema.json` has no way to name a plugin
server as the tracker, so the manifest writes `tracker: plugin:servicenow/servicenow` — a convention
mirroring the webhook route `/webhooks/plugins/{plugin}/{server}` — until S43-07 settles the form.

Validated by `tranibor plugin validate` (manifest) and the core's workflow parser (strict). Run end to end
on an operator's dev cluster on 2026-11-24 (core 0.29.0, plugin 0.2.9, Basic authentication, the queue poll
and not the Business Rule's delivery): a new incident opened a work item, the triage ran, the review was
settled and the apply step, approved by a second person, wrote the classification and the work note once.

## Without the plugin's server

This template needs the plugin's server: the triager calls its tools and the apply step writes through it.
Where that server does not run (Docker Compose, a laptop), use
[`itsm-incident-triage-builtin`](../itsm-incident-triage-builtin/README.md): the same steps on the core's own
ServiceNow tracker, with an agent that calls no tool and an apply step through the core effect
`tracker.update` (core 0.30.2 and later).
