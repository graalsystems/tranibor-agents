# boondmanager-records

The ordinary records of a BoondManager, for a person and their assistant: search, read, create, change up to fifty at a
time, delete. Each call is signed with that person's own BoondManager token, so BoondManager applies their rights.

It is not the [`boondmanager`](../boondmanager) plugin, which serves five profiles to workflows. The two are separate
connectors on purpose: this one can be opened to a small group, with its own call budget, and it serves nothing of pay
or absences.

| Tool | What it does |
| :-- | :-- |
| `describe_record_types` | The seventeen types, whether each may be written, and the fields of one |
| `get_dictionary` | What the codes of this BoondManager mean |
| `search_records` | One type, by words, link, state, type, manager, agency or day of last change |
| `get_record` | One record |
| `create_record` ✋ | One record |
| `update_records` ✋ | One to fifty records of one type, under one approval |
| `delete_record` ✋ | One record, under its exact name |

✋ approved by a person first. Each has a `…_preview` read with the same arguments: the platform calls it to show, on the
card, what would change in words (`state: Client (1) → Archived (2)`).

- **Closed by default.** `writable_record_types` lists the types to open; `allow_delete` is separate. Invoices, supplier
  invoices, payments, agencies and poles are read only whatever the settings say.
- **A change states what it replaces.** Each record is read again just before it is written. One whose value is no longer
  the one stated in `was` is left alone and reported. The answer gives `before` and `after`: sending them back swapped
  undoes the change.
- **Never blindly resent.** No call is retried. A creation or a deletion without an answer says so and asks to look first.
- **Never served**: salaries, daily costs, margins, expenses, bank details, birth, health and civil data, evaluations,
  comments on a person, contracts, absences, and the actions logged on a candidate or an employee. `withheld` names the
  fields a record holds and the server does not show. A free text (a comment, a call report) is served as typed, with
  IBAN-shaped values masked: it may still quote something private.

## Tests

`uv run pytest` runs on a small BoondManager in memory. `tests/test_mock.py` also runs the real client against the
`boondmanager_mock` simulator (0.17.0 or later) when it is installed, and is skipped otherwise.

**Nothing here has written to a real BoondManager.** The bodies follow its public OpenAPI
(https://doc.boondmanager.com/api/) and the simulator. Products, positionings and supplier invoices, which the simulator
does not hold, are proved on the fake only. Make the first writes on test records, as the
[procedure](procedures/connector.mcp.boondmanager-records.md) says.

## Versions

- **0.1.0** - first version.
