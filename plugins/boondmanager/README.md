# boondmanager

The BoondManager provider of the [`time-billing`](../time-billing) profile (`time-billing/time-billing@1`): an MCP
server that serves the profile's nineteen operations (fourteen reads, five governed writes) for a services
company's BoondManager. It brings no agent and no workflow; agents name the profile, never the product.

- **Two read engines**, chosen per instance: BoondManager's REST API, or a PostgreSQL mirror with a documented
  schema.
- **Writes** (a draft invoice and its discard, the validation, rejection and reopening of an expense line) go
  through the REST API, always under a person's approval, idempotent through the platform's `action_key`.
- **A daily call ceiling**, below BoondManager's budget, counts every call the server sends.
- **No bank detail** in or out; nothing is paid, issued or sent.

What the mapping assumes and what BoondManager cannot serve: [`server/PROFILE.md`](server/PROFILE.md). How to
connect it: `procedures/connector.mcp.boondmanager.md`. The descriptor `servers/boondmanager.yaml` is generated
from the profile (`server/scripts/render_descriptor.py`).

Develop in `server/`: `uv run ruff check . && uv run mypy --strict src && uv run pytest -q`. The tests run on the
server's fake; `tests/test_api_engine.py` also plays the REST engine against the private BoondManager simulator
when it is installed (`uv pip install -e <boondmanager-mock>`) and skips otherwise, and the real-PostgreSQL test
runs with `BOOND_TEST_PG_DSN` set.
