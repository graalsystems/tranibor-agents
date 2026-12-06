# pennylane plugin

The Pennylane server of the [`accounting`](../accounting/README.md) profile: it serves `accounting/accounting@1`
from a company's books in Pennylane (Company API v2), read only. Install it with the `accounting` plugin; the
agents that use the profile name no provider.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `pennylane` 0.1.0, requires `accounting` |
| Server | [`servers/pennylane.yaml`](servers/pennylane.yaml), [`server/`](server) | `implements: [accounting/accounting@1]`, over the Company API v2, and its `fake` |
| Procedure | [`procedures/connector.mcp.pennylane.md`](procedures/connector.mcp.pennylane.md) | a token with five read scopes, what each tool reads, revocation |

```sh
tranibor plugin validate plugins/pennylane --profiles-from plugins
cd plugins/pennylane/server && uv sync --all-extras --dev && uv run pytest -q
```

Run `validate` on a clean tree (no `server/.venv`, no caches).

## Connector

One company token per instance (`Authorization: Bearer`), read scopes only; the server only ever sends GET.
Listings walk Pennylane's cursor pages, replaying the same `filter` on each (the cursor does not carry it). Egress
is `app.pennylane.com` only. An instance names itself with `TRANIBOR_INSTANCE_NAME` (default `pennylane`).

## Tools

The profile's nine tools, all `access: read`. Any argument a tool does not declare, and any bank detail in the
arguments, is refused before Pennylane is called; a supplier's IBAN is never mapped, and IBAN-shaped text in a
label comes back as `[bank detail removed]`.

## Fake

`PENNYLANE_FAKE=1` serves an invented company, Boréal Conseil, on 1 December 2026, with the profile's three scenes:
customer invoices overdue by 92, 31 and 10 days (the last one partly paid), a transaction whose label carries an
IBAN, and a supplier invoice without its file; a supplier invoice's label also asks for a change of bank details.
