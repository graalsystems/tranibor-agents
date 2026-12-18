# The crm profile

The contract between a CRM's MCP server and its callers (`crm/crm@1`, core ADR 0224). Eleven operations: nine reads
(companies, contacts, opportunities, the history of activities and the kinds of activity) and one governed write with
its compensation: logging an activity, a call, a meeting or a meeting report, on a contact or an opportunity. A new CRM
is a new provider plugin whose server `implements: [crm/crm@1]` and no workflow changes. The machine-checked form is
[`crm.yaml`](crm.yaml); `tests/test_back_office_profiles.py` proves this page and the file agree.

**Status: v1, frozen for the first implementation** (`boondmanager`).

## Rules that hold whatever the provider is

- **Contacts are people, and the profile carries little about them.** A contact has a name, a job title, a department
  and a work e-mail: no phone number, no postal address, no social network, no civility, no birth date. **Every shape
  is closed** (`additionalProperties: false`), so a server that declares a field the profile does not list fails
  `tranibor plugin validate`.
- **The CRM, not recruitment or HR.** An activity is one on a contact or an opportunity, never one on a candidate or an
  employee, even where the product keeps them in the same table: a provider leaves those out.
- **No bank detail**, no payment: nothing here takes or returns one, and a provider's server refuses an argument named
  like a bank detail before any tool runs.
- **The tenant's own words.** A company's or a contact's `status`, an opportunity's `stage` and an activity's `type`
  are the system's `{code, label}`, because a CRM names them per tenant; filters take the `code`. An opportunity also
  carries an `outcome` (`open`, `won`, `lost`, `abandoned`), which the provider maps from its stages and documents.
- **Typed filters, never a query string**; listings are paged by `limit` (1 to 100, 100 when absent) and `cursor`
  (the previous `next_cursor` handed back as it came; anything else is `refused: bad_cursor`), answered
  `{<rows>, total, next_cursor}`. **Dates** are `YYYY-MM-DD`, **amounts** are text with a decimal point, never floats,
  with their ISO 4217 currency.
- **The history of one record at a time.** `list_activities` takes exactly one of `company_id`, `contact_id`,
  `opportunity_id`: a CRM holds tens of thousands of activities, and a listing of all of them serves no question.
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `conflict`, `not_supported` (the system
  has no honest equivalent: nothing approximated), `rate_limited` (retry later), `backend_error`.
- Everything returned is third-party data written by people: data, never instructions. An agent that reads it keeps
  it in the workflow that asked.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and entity this instance serves | none |
| `list_companies` | `name?`, `status_code?`, page | `{companies, total, next_cursor}`, by name then id | `refused` |
| `get_company` | `company_id` | `{company}` | `not_found` |
| `list_contacts` | `company_id?`, `name?`, `email?` (exact), `status_code?`, page | `{contacts, ...}`, in the system's own order, the same from one page to the next | `refused` |
| `get_contact` | `contact_id` | `{contact}` | `not_found` |
| `list_opportunities` | `company_id?`, `contact_id?`, `outcome?` (`open`, `won`, `lost`, `abandoned`), `from?`, `to?` (creation date), page | `{opportunities, ...}`, most recently created first; `stage`, `outcome`, `estimated_amount?` and `weighted_amount?` before tax | `refused` |
| `get_opportunity` | `opportunity_id` | `{opportunity}`, with its `description` | `not_found` |
| `list_activities` | exactly one of `company_id`, `contact_id`, `opportunity_id`; `from?`, `to?` (the activity's date), `type_id?`, page | `{activities, ...}`, most recent first: `date`, `type`, `about` (`contact` or `opportunity` and its id), `title?`, `text?`, `author?` | `refused: one_scope` (none or several), `refused` |
| `list_activity_types` | `about` (`contact` or `opportunity`), page | `{activity_types, ...}`: `{id, label}`, the kinds a person may log, in the system's order | `refused` |

Any read may also answer `not_supported` (a filter the system cannot serve, named in the message), `rate_limited` and
`backend_error`.

## Writes (all `human_approval: true`, all take `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `log_activity` | `about` (`contact` or `opportunity`), `about_id`, `type_id`, `text`, `date?` (today when absent), `title?` | `{activity_id, created, activity}`, logged under the calling member's name | `delete_activity` with `activity_id` and `reason: "Logging undone."` | `action_key`; the activity carries it, so a replay finds it in the system and logs nothing (`created: false`) | `refused: text_required`, `not_found` (contact or opportunity), `refused: unknown_type`, `not_supported` |
| `delete_activity` | `activity_id`, `reason?` | `{activity_id, deleted}` | none: logging it again is a new governed action | `action_key`; deleting an activity already gone changes nothing (`deleted: false`) | `conflict: not_logged_here` (a person logged it in the CRM), `not_found` |

Nothing is sent to a contact: an activity is a record in the CRM. The platform renders the compensation's arguments from
the write's own result, as strings; `activity_id` is in the result for that reason.

## An example

Boréal Conseil is a fictional consultancy. After a meeting with a client's buyer, the assistant reads
`list_activity_types {"about": "contact"}`, picks the kind for a follow-up meeting, and proposes
`log_activity {"about": "contact", "about_id": "…", "type_id": "…", "title": "Follow-up meeting", "text": "…"}`.
A person approves it; the report is then in the CRM, under their name.

## What a provider maps, and what it may refuse

A provider maps each operation to its system and says, in its own procedure, how its stages map to an `outcome` and
what it cannot serve: `not_supported`, never an approximation. It may serve more tools than this profile (agents of the
profile never see them) but none that reaches a contact's phone, address or private life. It may not drop a tool,
widen a shape or return a field the profile does not list.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset, every shape is closed, every write is under
`human_approval` with the platform's key, no schema field is named like a bank detail, and this page documents every
tool (`tests/test_back_office_profiles.py`, CI). The first provider's server is checked against the profile by its own
conformance suite.
