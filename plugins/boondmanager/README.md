# boondmanager

The BoondManager provider of two profiles: [`time-billing`](../time-billing) (`time-billing/time-billing@1`) and, since
0.2.0, [`hr-admin`](../hr-admin) (`hr-admin/hr-admin@1`). One MCP server serves the nineteen operations of the first
(fourteen reads, five governed writes) and the five reads of the second, which share `get_provider` and
`list_absences`: twenty-two tools, for a services company's BoondManager. It brings no agent and no workflow; agents
name a profile, never the product.

- **Two read engines**, chosen per instance: BoondManager's REST API, or a PostgreSQL mirror with a documented
  schema.
- **Writes** (a draft invoice and its discard, the validation, rejection and reopening of an expense line) go
  through the REST API, always under a person's approval, idempotent through the platform's `action_key`.
- **A daily call ceiling**, below BoondManager's budget, counts every call the server sends.
- **No bank detail** in or out; nothing is paid, issued or sent.
- **HR administration, read only** (`hr-admin/hr-admin@1`), for a company whose absences and pay variables live in
  BoondManager rather than in a directory-only HR account: absences, arrivals and departures from the contracts' dates, and the advantages paid as
  pay variables. Always through the REST API, one call per person (BoondManager has no bulk route). **Never a salary,
  a gross or net amount, a contract's pay, a bank or a medical detail.** Leave counters are `not_supported`; a pay
  variable's state is always `draft` because BoondManager has none (hr-admin finding tranibor-agents#109).

What the mapping assumes and what BoondManager cannot serve: [`server/PROFILE.md`](server/PROFILE.md). How to
connect it: `procedures/connector.mcp.boondmanager.md`. The descriptor `servers/boondmanager.yaml` is generated
from the profile (`server/scripts/render_descriptor.py`).

Everything HR was proved on the BoondManager simulator and a stubbed API only; **nothing has run against a real
BoondManager** (see `server/PROFILE.md`, "The HR profile").

Develop in `server/`: `uv run ruff check . && uv run mypy --strict src && uv run pytest -q`. The tests run on the
server's fake; `tests/test_api_engine.py` also plays the REST engine against the private BoondManager simulator
when it is installed (`uv pip install -e <boondmanager-mock>`) and skips otherwise, and the real-PostgreSQL test
runs with `BOOND_TEST_PG_DSN` set.
