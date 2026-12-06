# boondmanager plugin

The BoondManager server of the [`time-billing`](../time-billing/README.md) profile: it serves
`time-billing/time-billing@1` from a BoondManager tenant (external API), every write under human approval. Install it
with the `time-billing` plugin; the agents that use the profile name no provider.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `boondmanager` 0.1.0, requires `time-billing` |
| Server | [`servers/boondmanager.yaml`](servers/boondmanager.yaml), [`server/`](server) | `implements: [time-billing/time-billing@1]`, over BoondManager's external API, and its `fake` |
| Procedure | [`procedures/connector.mcp.boondmanager.md`](procedures/connector.mcp.boondmanager.md) | dedicated API user, minimal rights, what each tool reads, revocation |

```sh
tranibor plugin validate plugins/boondmanager --profiles-from plugins
cd plugins/boondmanager/server && uv sync --all-extras --dev && uv run pytest -q
```

Run `validate` on a clean tree (no `server/.venv`, no caches).

## Connector

Calls are authenticated with an HS256 JWT over the API user's token and the application's client token, signed with
the client key (`X-Jwt-Client-Boondmanager`). `entities` limits the instance to some agencies (legal entities);
records of any other agency are left out of every answer, and a read of one by id is `not_found`. Egress is
`ui.boondmanager.com` only. An instance names itself with `TRANIBOR_INSTANCE_NAME` (default `boondmanager`): that is
what `get_provider` answers.

## Tools and governance

The profile's nineteen tools, with its governance floor kept:

| Tool | Access | Governance |
|:--|:--|:--|
| the sixteen reads | read | none; amounts are text, absences carry a kind and never a reason, IBAN-shaped text is masked |
| `create_invoice_draft` | write | human approval, `action_key`; a draft only, beyond what remains on the order is `conflict`; compensated by `delete_invoice_draft` |
| `delete_invoice_draft` | write | human approval, `action_key`; only a draft |
| `validate_expense_report` | write | human approval, `action_key`; validating is not paying |

Any argument a tool does not declare, and any bank detail in the arguments, is refused before BoondManager is
called. No tool issues or sends an invoice, validates or rejects a timesheet, or touches a payment.

## Fake

`BOONDMANAGER_FAKE=1` serves an invented firm, Boréal Conseil (two agencies), in November 2026, with the profile's
three scenes: Eden Moreau has no timesheet, order `BX-2026-17` has 1 000.00 left, and Lou Bernard's expense report
has no receipt.
