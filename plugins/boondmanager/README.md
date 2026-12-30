# boondmanager

The BoondManager provider of five profiles: [`time-billing`](../time-billing) (`time-billing/time-billing@1`), since
0.2.0 [`hr-admin`](../hr-admin) (`hr-admin/hr-admin@1`), since 0.6.0 [`crm`](../crm) (`crm/crm@1`), since 0.7.0
[`expenses`](../expenses) (`expenses/expenses@1`) and since 0.9.0 [`purchases`](../purchases) (`purchases/purchases@1`). One MCP server serves the nineteen operations of the first
(fourteen reads, five governed writes), the five reads of the second, which share `get_provider` and `list_absences`,
the eleven of the third (nine reads, two governed writes, `get_provider` shared), the three of the fourth
(`list_expense_types` and the governed write `record_card_expenses`, `get_provider` shared) and the five of the fifth
(three reads and the governed writes `open_card_purchase` and `record_card_month`, `get_provider` shared):
thirty-eight tools, for a services company's BoondManager. Since 0.11.0 it also serves twenty-six generic tools over any
record ([below](#any-record-as-a-person)). It brings no agent and no workflow; agents name a profile, never the product.

- **Reads and writes go through BoondManager's REST API**, signed with the token of the member the call is made for, so
  BoondManager decides what each member may read.
- **Writes** (a draft invoice and its discard, the validation, rejection and reopening of an expense line) are
  always under a person's approval, idempotent through the platform's `action_key`.
- **Expense lines a sync records** (`expenses/expenses@1`): the expense types of a person's agency, and card payments
  added to their monthly expense report under approval, each line once (`[source:<id>]` first in its title, read back
  before any write), one outcome per line. **From BoondManager's public OpenAPI, not run against a real tenant**: the
  `PUT` that replaces a report's lines, a title's length, what `tax` means, receipts (none sent). See
  `server/PROFILE.md`, "The expenses profile".
- **A business card's months** (`purchases/purchases@1`): the ADV team's yearly purchase per card (`CB <entity>
  <initials> <year>`), a month's card payments written on that month's payment (total, paid state, `NA`, the day, a
  table and a marker in the comments) with ONE recap PDF the server writes, each month once; next year's purchase
  copied from this year's. **Not run against a real tenant**: the bodies of `POST /purchases`, `POST /payments`,
  `PUT /payments/{id}` and `POST /documents`. See `server/PROFILE.md`, "The purchases profile".
- **A daily call ceiling**, below BoondManager's budget, counts every call the server sends.
- **No bank detail** in or out; nothing is paid, issued or sent.
- **HR administration, read only** (`hr-admin/hr-admin@1`), for a company whose absences and pay variables live in
  BoondManager rather than in a directory-only HR account: absences, arrivals and departures from the contracts' dates, and the advantages paid as
  pay variables. Always through the REST API, one call per person (BoondManager has no bulk route). **Never a salary,
  a gross or net amount, a contract's pay, a bank or a medical detail.** Leave counters are `not_supported`; a pay
  variable's state is always `draft` because BoondManager has none (hr-admin finding tranibor-agents#109).

- **CRM** (`crm/crm@1`): companies, contacts, opportunities and the history of actions, read from BoondManager's search
  rows narrowed by its own references (`CSOC`, `CCON`, `AO`), and an action logged on a contact or an opportunity under
  a person's approval. A contact is a name, a job title, a department and a work e-mail: never a phone, a town or a
  social network. The actions of candidates and resources, in the same table, are never read.

## Any record, as a person

For a person and their assistant, not for a workflow: search, read, create, change, delete, one by one or by lists. Each
call is signed with that person's own token, so BoondManager applies their rights: two people of the same connector see
and do different things. It opens writes only once an administrator lists the types.

| Tool | What it does |
| :-- | :-- |
| `describe_record_types` | The types served, how each is searched, whether it may be written, and the fields of one |
| `get_dictionary` | What the codes of this BoondManager mean |
| `search_records` | One type, by words, link, state, type, manager, agency, day or month |
| `get_record` | One record |
| `get_record_rights` | What the person may do with a record in BoondManager itself |
| `get_my_account` | Whose BoondManager account the calls are made with |
| `run_report` 🔒 `costs` | BoondManager's own reporting: synthesis, companies, projects, employees, plans |
| `read_document` 🔒 `documents` | The text of an attached file: PDF with a text layer, Word, text |
| `create_record` ✋ | One record |
| `update_records` ✋ | One to fifty records of one type, under one approval |
| `bulk_create_records` ✋ | Up to a hundred new records of one type, under one approval |
| `bulk_update_records` ✋ | The same new values (a state, a manager, an agency) on up to a hundred records, under one approval |
| `delete_record` ✋ | One record, under its exact name |
| `bulk_delete_records` ✋ | Up to a hundred records, each under its exact name, under one approval |
| `decide_reports` ✋ 🔒 | Validate, reject or reopen up to fifty timesheets, expense reports or leave requests |
| `set_flag` ✋ | Put a flag on up to fifty records, or take it off |
| `attach_document` ✋ 🔒 `documents` | One file of at most 1 MB |
| `delete_document` ✋ 🔒 `documents` | One file, also behind `allow_delete` |

✋ approved by a person first. Each has a `…_preview` read with the same arguments: the platform calls it to show, on the
card, what would change in words (`state: Client (1) → Archived (2)`). 🔒 refused until its family is opened.

- **The card shows everything, or there is no card.** The platform shows twenty lines of a card and cuts each at five
  hundred characters. This server packs what a write does into lines that fit; a write that does not fit is refused, and
  the same check runs again before the write. In a batch, one record that cannot be changed stops the card, and the
  answer says which to leave out. This needs `confirm_argument` set to `confirm`: the server does not start with types
  open to writing and without it.
- **In the person's language.** The preview also answers a `card`, worded in English and French, which the console shows
  instead of the fields; the arguments stay one click away, under *Details*. A change shows the value it replaces beside
  the new one, and several records are a table: a row for each, a column for each field.
- **A long list is one card.** The card of a bulk change counts the records and tells once, for all those it is true of,
  what changes (`state: Client (1) → Archived (2), for these 90:`), then names them. The card of a bulk deletion counts
  the records and names every one; names too long for a hundred of them mean fewer records, never a shorter card. One
  that fails, or no longer has the approved name, is left alone and stops no other. A hundred records are about three
  hundred BoondManager calls: a batch the day's budget cannot finish is refused before its card.
- **Closed by default.** `writable_record_types` lists the types to open; `allow_delete` opens deletions, separately.
- **A change states what it replaces.** Each record is read again just before it is written. One whose value is no longer
  the one stated in `was` is left alone and reported. The answer gives `before` and `after`: sending them back swapped
  undoes the change, lines added or removed included.
- **A list of lines is written whole** (an invoice's lines, a timesheet's days). The card says which lines go, which come
  and how many there are. BoondManager documents no way to send back a line's receipt: the card says that a line holds
  one, and the answer says so if it is gone.
- **A name is looked for in names.** `search_records` looks for a person by their name; `keywords_in` widens it to skills,
  or to the text of CVs with the `documents` family. A link BoondManager does not search by is refused, not ignored.
- **Never blindly resent.** No call is retried. A creation or a deletion without an answer says so and asks to look first.

### Sensitive data

Eight families, all closed, for the generic tools. A closed one is not even read: its types and its tools are refused
before any call. The tools of the five profiles do not look at this list: they serve what the profile says, under the
person's own rights, and `serve_pay_variables` set to false closes `list_pay_variables`. Opening
one, in `sensitive_data`, is a decision of whoever answers for personal data in your organisation.

| Family | What it opens |
| :-- | :-- |
| `activity_reports` | Timesheets, expense reports, the validations waiting on them |
| `absences` | Leave requests, leave accounts, inactivities |
| `pay` | Employment contracts, advantages, a candidate's salary (with `private_data`) |
| `costs` | Daily costs, margins, simulations, the reporting. A plan needs `absences` too, a project's productivity `activity_reports`; indicators of a closed family are left out |
| `private_data` | Address, birth, civil status, comments and evaluations of a candidate or an employee |
| `personnel_actions` | The actions logged on a candidate or an employee |
| `documents` | Attached files, CVs and contracts included, and the search in their text |
| `accounts` | User accounts, webhooks and the activity log, read only |

**Never served, whatever the settings**: bank details, factoring details and social security numbers. `withheld` names the
fields a record holds and the server does not show. A free text (a comment, a call report) and the text of a file are
served as written, with the IBANs masked: they may still quote something private. A text holding a masked value cannot
be written back.

A file is read in a separate process, without the tokens, stopped past its time or its memory.

**Left out on purpose**: creating forms (BoondManager sends an e-mail), creating webhooks (data leaves on its own),
writing accounts and roles, sending or certifying invoices, bank transactions and SEPA files. Task lists, threads and
calendars too: BoondManager does not document what they take.

### What was proved

**No generic tool has written to a real BoondManager.** The tests run on a small BoondManager in memory; every call it
gets is checked against `tests/records/boond_api.json`, what BoondManager's OpenAPI says of its routes, parameters and
bodies, and `tests/records/test_mock.py` runs the real client against the `boondmanager_mock` simulator (0.17.0 or
later) when it is installed. Two bodies are uncertain even on paper: that of an attached file, and that of a new
supplier invoice. Make the first writes on test records, one per type, as the
[procedure](procedures/connector.mcp.boondmanager.md) says.

## More

What the mapping assumes and what BoondManager cannot serve: [`server/PROFILE.md`](server/PROFILE.md). How to
connect it: `procedures/connector.mcp.boondmanager.md`. The descriptor `servers/boondmanager.yaml` is generated
from the profiles and the live tools (`server/scripts/render_descriptor.py`).

Everything HR was proved on the BoondManager simulator and a stubbed API only; **nothing has run against a real
BoondManager** (see `server/PROFILE.md`, "The HR profile").

## Versions

- **0.13.0** - a card a person reads at a glance. Beside its fields, each preview of a generic write answers a `card`: a
  title that says the whole gesture ("Create the contact Ada Martin", "Change 12 companies"), the fields by their names
  and the codes by their labels, the old value beside the new, a list as a table, in English and in French. The console
  shows it from the core that carries core ADR 0284's amendments S63-186 and S63-187; an older one shows it as one more
  field: upgrade the core first. `bulk_create_records` creates up to a hundred records of one type under one approval;
  a record with a list of lines or a long text is created alone. No setting or permission changes.
- **0.12.0** - long lists. `bulk_update_records` gives the same new values to up to a hundred records, and
  `bulk_delete_records` deletes up to a hundred, each under its exact name. One approval per call, on a card that names
  every record. Deletions stay closed until `allow_delete` is true. Nothing else changes.
- **0.11.0** - the `boondmanager-records` plugin joins this one: one connector, one token per person, one budget. Its
  twenty-two generic tools are served beside the profiles', unchanged, and only read until `writable_record_types` lists
  types. Opening types needs `confirm_argument` and `verify_member_identity`: the server does not start without them. New
  settings: `writable_record_types`, `sensitive_data`, `allow_delete`, `confirm_argument` and `serve_pay_variables` (true
  when empty). An installation that changes no setting keeps its thirty-eight tools as they were and gains the generic
  reads. **`boondmanager-records` gets no further version**: move its settings here, have each person give their token
  to this connector, then uninstall it.
- **0.10.0** - `daily_call_share_per_person` (optional, percent): one person cannot spend the whole of `daily_call_limit`
  any more. Empty by default: nothing changes.
- **0.9.2** - the server declares `data_class: secret` (core ADR 0351): what it can return is human-resources, payroll, accounting and purchasing data. No tool changes. Requires core 0.34.3 or later, the first release whose plugin-server schema accepts `data_class`.
- **0.9.1** - the help of the member's `user_token` names the page where it is and links it: your user menu > My Boond
  account, API section (https://ui.boondmanager.com/boondmanager/my-account/settings). The `client_token` and
  `client_key` say where they are: Administrator, Developer space, API / Sandbox
  (https://ui.boondmanager.com/administrator/developer/apisandbox), no longer "Settings, Security, API access". Both
  routes read in BoondManager's own web app on 2026-12-22, not opened signed in. A console that links the `https:`
  address ending a field's help (core S91-34) shows it as "Where to find it"; an older one shows the text.
- **0.9.0** - the provider of `purchases/purchases@1` (new plugin `purchases`, required): `get_purchase_settings`,
  `list_card_purchases`, `open_card_purchase` and `record_card_month`, what an automation (core ADR 0334) needs to
  record the monthly card payments of a business card on its yearly BoondManager purchase, as the ADV team does by
  hand: the month's payment gets the total, state 2 or 5 (a receipt missing), `NA`, the day, a table of the payments
  and a marker in its comments, and one recap PDF (written by the server, no dependency). A month whose payment holds
  a marker is `already_there`; one filled in by hand is `refused` unless `replace_manual`. Proved on the fake, on a
  stand-in of the routes and on the simulator (`boondmanager-mock` 0.15.0), **not on a real tenant**: the four write
  bodies are assumed. The first real write must be made with the ADV team member's own token on a test purchase.
- **0.8.0** - the option `verify_member_identity` (off by default): every call checks that the member's API user token
  belongs to the person it is made for, from BoondManager's `current-user` (its login or first e-mail against the
  person's address, which the platform sends since `member_email: true`, core ADR 0339), and a colleague's token is
  refused `not linked` before anything is read or written. One counted call per token per hour. The core floor moves to
  0.33.6, the first core that knows `member_email`.
- **0.7.1** - the member's `user_token` is `required: true` (core >= 0.33.2, ADR 0334 §10): a call for a member who has
  not set it is refused by the platform before it leaves, with the link to My account, instead of reaching the
  server and coming back `not linked`. The core floor moves to 0.33.2, the first core that reads `required`.
- **0.7.0** - the provider of `expenses/expenses@1` (new plugin `expenses`, required): `list_expense_types` and
  `record_card_expenses`, what a person's automation (core ADR 0334) needs to record company card payments as lines of
  that person's expense report. A new report is created when the month has none; the lines it holds are sent back
  whole with the new ones, and the report is read after the write to prove nothing was lost. Proved on the fake, on
  a stand-in of BoondManager's routes and on the simulator (`boondmanager-mock` 0.14.0), not on a real tenant: see
  `server/PROFILE.md`. The fake gains a December draft report (`ER-5`), so it lists seven expense lines.
- **0.6.1** - `list_contacts` promises BoondManager's own order, the one measured, no longer a sort by name
  (`crm` 0.1.1, same profile `crm/crm@1`). The CRM reads, and `log_activity`, its replay and `delete_activity`,
  ran on a production tenant (2026-12-18; the write on a test contact).
- **0.6.0** - implements `crm/crm@1` (plugin `crm` 0.1.0): `list_companies`, `get_company`, `list_contacts`,
  `get_contact`, `list_opportunities`, `get_opportunity`, `list_activities`, `list_activity_types`, and the governed
  `log_activity` with its compensation `delete_activity`. Measured on a production tenant (2026-12-18, read only):
  `keywords=CSOC/CCON/AO<id>` narrows contacts, opportunities and actions; `opportunityStates[]` (not `states[]`)
  narrows opportunities; repeated codes of a filter add up; the search rows carry the related names in `included`,
  so a page is one call; the details have no state, so a record is read from its search row. The write
  (`POST /actions` with `dependsOn`, `DELETE /actions/{id}`) was not run against a production tenant. New setting
  `opportunity_outcomes`.
- **0.5.1** - an invoice or a project in another currency than EUR no longer fails the listing: the currency codes
  are the ones a production tenant declares (0 EUR, 1 USD, 2 GBP, 3 CHF, 4 COP, 5 BRL, 6 MXN), where 0.5.0 knew EUR only
  and a USD invoice of November 2026 made `list_invoices` answer `not_supported`. Found by running 0.5.0 against that
  tenant, read only. And `get_project` reads the project's search row (`keywords=PRJ<id>`): BoondManager's detail
  `/projects/{id}` has no `endDate`, so a project over since 2019 was `active` there and `closed` in `list_projects`
  (seen through the back-office assistant in production).
- **0.5.0** - measured on a production BoondManager (2026-12-18), two corrections.
  **Fewer calls.** `list_projects`, `list_orders`, `list_invoices` and the drafts of an order are narrowed by
  BoondManager: a client, project or order is a reference in `keywords` (`CSOC<id>`, `PRJ<id>`, `BDC<id>`, ANDed), a
  state is `states[]`. An `*Id` parameter would be ignored and answer the whole table. The related orders, projects,
  companies and people are read by id when they are four or fewer, by a walk otherwise. Every filter is still applied
  here on what comes back, so a filter BoondManager drops costs calls, never a wrong answer. Measured on that tenant:
  the invoices of one client cost a few calls instead of about sixteen, and finding an order's drafts one call
  instead of eight pages.
  **The state codes were wrong.** Invoices: 0 edited, 1 transmitted, **2 unpaid** (was read as `paid`), **3 paid**
  (was unknown, so any listing holding a paid invoice failed `not_supported`), 4 followed up, 6 cancelled with a credit
  note, 10 pro forma. Orders: **0 archived** (was read as `draft`), 1 current. These are the new defaults, and two
  settings, `invoice_states` and `order_states`, map a tenant's own codes. Only code 0, the state this server creates,
  is discarded or counted as an order's draft: a pro forma is listed as `draft` and never discarded.
- **0.4.1** - a member whose rights hide a manager or a client can read the project: the hidden record was an error that
  took the whole listing with it. The name is absent, the id stays. A listing no longer spends one call per hidden person,
  and a collection the member may not read costs one call. A hidden order or project is still an error: read as "none",
  it would drop an invoice from its client's list.
- **0.4.0** - the `postgres` read engine is removed, with its settings (`read_engine` and the five `postgres_*`
  fields): it asked every administrator for a database the connector does not need, and it answered from the mirror
  without looking at the member's token, so any user of the connector could read what BoondManager would refuse them.
  **Breaking** for an instance on `read_engine: postgres`: its reads now go to the REST API, count against
  `daily_call_limit` and need the member's token. An instance on `api` changes nothing; its stored `read_engine` is
  ignored. `validator_resource_id` becomes optional: without it the three expense decisions are `not_supported` and
  everything else is served.
  Two changes to the per-person HR reads (`list_pay_variables`, `list_movements`). **Security:** the answer held for 60
  seconds is now the calling member's alone; since 0.3.0 it could be served to another member, even one with no token.
  And asked for the whole company, they are `not_supported` when the headcount exceeds a quarter of `daily_call_limit`.
- **0.3.1** - requires core 0.31.7, the first release that serves `member_secret_fields` (ADR 0278); a core
  before it would not carry the member's token. No change to the server's behaviour.
- **0.3.0** - each member's own API user token (core ADR 0278, `member_secret_fields`): the call to BoondManager is
  signed with the token of the person it is made for. **Breaking:** the organisation-level `user_token` field is
  removed (an installed instance must drop it; `clientToken`/`clientKey` stay the organisation's), and a call without
  the member's token, a scheduled or person-less call included, is `not linked`. Needs a core that serves ADR 0278.
  The `postgres` read engine needs no token; writes and `api` reads do.
- **0.2.0** - also the `hr-admin/hr-admin@1` provider.

Develop in `server/`: `uv run ruff check . && uv run mypy --strict src && uv run pytest -q`. The tests run on the
server's fake; `tests/test_api_engine.py` also plays the REST engine against the private BoondManager simulator
when it is installed (`uv pip install -e <boondmanager-mock>`) and skips otherwise.
