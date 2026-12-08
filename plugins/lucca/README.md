# lucca plugin

Lucca as the HR administration of a company, **read only**: its own MCP server on Lucca's public API, the first provider
of the `hr-admin` profile (`hr-admin/hr-admin@1`). The agents that use the profile name it, never Lucca, so a provider can
change without a workflow changing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `lucca` 0.1.0; requires `hr-admin` `>=0.1.0,<1.0.0`; core `>=0.30.0,<1.0.0` |
| Server descriptor | [`servers/lucca.yaml`](servers/lucca.yaml) | the image, `implements: [hr-admin/hr-admin@1]`, the five reads with the profile's own schemas, egress to the account's own host, the fake |
| Server | [`server/`](server) | Python 3.12, `mcp`, `httpx`; built, signed (cosign, keyless) and published by CI |
| Procedure | [`procedures/connector.mcp.lucca.md`](procedures/connector.mcp.lucca.md) | the key and its read access, the mapping, what is not served, the limits, the errors |
| Evals | [`server/evals/hr-admin-stories.yaml`](server/evals/hr-admin-stories.yaml) | sixteen stories of an HR and payroll team, played on the fake by `server/tests/test_evals.py`, with the guards removed to prove they go red |

## What it does and does not

- Five tools, all reads: `get_provider`, `list_absences`, `list_leave_balances`, `list_movements`, `list_pay_variables`.
- **`list_leave_balances` is `not_supported`**: the pages of Lucca's public API this server was written from have no read
  of a leave counter. Nothing is derived or guessed.
- Also not served: the `state` filter of `list_pay_variables` (Lucca has no state: every variable reads `draft`), the
  contract type and departure category of a movement, and a leave counted in hours (`not_supported`, not turned into days).
- **One credential**: an API key of the Lucca account, sealed by the platform. Only `GET`, only the account's host.
- **No salary, no bank detail, no medical detail.** Lucca's user carries an IBAN, a social-security number and a
  remuneration; the server asks for the id, name, e-mail and contract dates only, drops every private field as it reads it,
  never reads a leave's comment, and refuses an argument named or shaped like a bank detail.
- A leave's kind and a pay variable's kind are the administrator's own names in Lucca: they are mapped by two optional
  settings (`leave_kinds`, `pay_kinds`), and what is not mapped is `other`.

## Tests

```sh
cd plugins/lucca/server
uv sync --all-extras --dev
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src && uv run pytest -q
```

The suite plays the server on its fake company (Lucca's dialect as its public reference describes it, traps included: a
leaves list that is a 400 without a date and an owner filter, one row per half day, `fields` projections, a user that
carries an IBAN, a comment that carries a medical word, a plain-text 429).

**Not proved**: anything against a live Lucca account; no key was available. See the procedure's last sections.

## Run it on the fake

```sh
LUCCA_FAKE=1 TRANIBOR_SERVER_TOKEN=dev-token uv run tranibor-lucca   # MCP at :8080/mcp
```
