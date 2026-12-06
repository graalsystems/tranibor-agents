# lucca plugin

The Lucca server of the [`hr-admin`](../hr-admin/README.md) profile: it serves `hr-admin/hr-admin@1` from a firm's
HR administration in Lucca, read only. Install it with the `hr-admin` plugin; the agents that use the profile name
no provider.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `lucca` 0.1.0, requires `hr-admin` |
| Server | [`servers/lucca.yaml`](servers/lucca.yaml), [`server/`](server) | `implements: [hr-admin/hr-admin@1]`, over the Lucca API and the legacy Absences API, and its `fake` |
| Procedure | [`procedures/connector.mcp.lucca.md`](procedures/connector.mcp.lucca.md) | a client application with five read scopes, an API key that reads the leaves, what each tool reads, what is not confirmed |

```sh
tranibor plugin validate plugins/lucca --profiles-from plugins
cd plugins/lucca/server && uv sync --all-extras --dev && uv run pytest -q
```

Run `validate` on a clean tree (no `server/.venv`, no caches).

## Connector

Two credentials, because Lucca serves the profile through two APIs (its documentation, read on 2026-12-06):

- **the Lucca API** (`/lucca-api/…`, `Api-Version: 2024-11-01`): employees, employments, job positions, departments,
  legal entities. A client application's OAuth client credentials (token from `accounts.world.luccasoftware.com`,
  five `*.readonly` scopes);
- **the legacy Absences API** (`/api/v3/leaves`): leaves, one record per half-day. An API key
  (`Authorization: lucca application=<key>`), the only authentication Lucca documents there.

Egress is the account's host and the token endpoint (`from_fields: [url, token_url]`; `token_url` admits one value).
The server only sends GET to the account. An instance names itself with `TRANIBOR_INSTANCE_NAME` (default `lucca`)
and serves the legal entities of `entities` (all those the credentials reach when empty).

## Tools

The profile's six tools, all `access: read`. Any argument a tool does not declare, and any bank detail in the
arguments, is refused before Lucca is called; IBAN-shaped text in a result is masked.

- **Minimised**: an employee is read from Lucca with its birth day, phone and employee number, a leave with its
  comment and its account's name; none of it leaves the server (`tests/test_tools.py` proves it on the fake, which
  carries them).
- **Leaves**: the half-days of the month, grouped per leave period and leave account; the days are the month's (a
  leave that crosses the month is cut at it). The kind comes from the account's name (built-in rules in French,
  English, Dutch and German; `leave_kinds` corrects one). Lucca does not tell a refused leave from a cancelled one:
  both read `cancelled`, listed only with `state: cancelled`.
- **Movements**: contracts (employments) that start or end in the window; a change of contract with no gap is
  neither an arrival nor a departure.
- **Leave balances**: `not_supported`. Neither API documents a read of balances. The profile asks a provider's fake
  for a negative balance: this one cannot serve it, and says so.

## Fake

`LUCCA_FAKE=1` serves an invented firm, Boréal Conseil (a French company and its Belgian subsidiary), in December
2026: a four-day paid leave, a two-day sick leave whose comment names an illness (never returned), an afternoon
half-day of RTT still requested, a half-day without pay ending at noon, a paid leave started on 30 November, a
cancelled one; an arrival on 14 December (an upcoming employee), a departure on 18 December, and a change of contract
on 1 December that is neither.
