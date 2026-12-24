# boondmanager-records

The records of a BoondManager, for a person and their assistant: search, read, create, change up to fifty at a
time, delete. Each call is signed with that person's own BoondManager token, so BoondManager applies their rights.

It is not the [`boondmanager`](../boondmanager) plugin, which serves five profiles to workflows. The two are separate
connectors on purpose: this one can be opened to a small group, with its own call budget.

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
| `delete_record` ✋ | One record, under its exact name |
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
- **Closed by default.** `writable_record_types` lists the types to open; `allow_delete` is separate.
- **A change states what it replaces.** Each record is read again just before it is written. One whose value is no longer
  the one stated in `was` is left alone and reported. The answer gives `before` and `after`: sending them back swapped
  undoes the change, lines added or removed included.
- **A list of lines is written whole** (an invoice's lines, a timesheet's days). The card says which lines go, which come
  and how many there are. BoondManager documents no way to send back a line's receipt: the card says that a line holds
  one, and the answer says so if it is gone.
- **A name is looked for in names.** `search_records` looks for a person by their name; `keywords_in` widens it to skills,
  or to the text of CVs with the `documents` family. A link BoondManager does not search by is refused, not ignored.
- **Never blindly resent.** No call is retried. A creation or a deletion without an answer says so and asks to look first.

## Sensitive data

Eight families, all closed. A closed one is not even read: its types and its tools are refused before any call. Opening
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

## Tests

`uv run pytest` runs on a small BoondManager in memory. Every call it gets is checked against `tests/boond_api.json`, what
BoondManager's OpenAPI says of its routes, parameters and bodies. `tests/test_mock.py` also runs the real client against the
`boondmanager_mock` simulator (0.17.0 or later) when it is installed, and is skipped otherwise.

**Nothing here has written to a real BoondManager.** Two bodies are uncertain even on paper: that of an attached file is
not in its OpenAPI, and that of a new supplier invoice needs a `typeOf` the page does not describe. The bodies follow its public OpenAPI
(https://doc.boondmanager.com/api/) and the simulator. What the simulator does not hold is proved on the fake only:
products, positionings, groupments, invoice changes, supplier invoices, flags, decisions on reports, contracts,
advantages, inactivities, files and reporting. Make the first writes on test records, one per type, as the
[procedure](procedures/connector.mcp.boondmanager-records.md) says.

## Versions

- **0.2.0** - every record type BoondManager documents a body for, the parts of a record (CV, administrative, simulation),
  decisions on reports, flags, files and reporting. Sensitive families, all closed. `updated_from` and `updated_to` of
  `search_records` become `date_from` and `date_to`, with `dated_by`. Invoices, supplier invoices and payments may be
  opened to writing. An installation that only reads keeps its settings: it reads the new ordinary types and nothing
  sensitive. One with types open to writing must set `confirm_argument` right after the upgrade
  (0.1.0 does not know it): the new server does not start until then.
- **0.1.0** - first version.
