# trica plugin

The service desk of trica in Tranibor. trica keeps the tickets, the forms and the approvals; Tranibor helps a
person file a request and writes internal notes on purchases. **It never approves, rejects or sends.**

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `trica` 0.1.0, no server, so no image |
| Procedure | [`procedures/connector.mcp.trica.md`](procedures/connector.mcp.trica.md) | the connectors `trica-desk` and `trica`, which tools to open, the HTTP trigger |
| Skill | [`skills/trica-desk`](skills/trica-desk/SKILL.md) | how to read the desk's answers and write a note |
| Assistant | [`assistants/desk-intake.yaml`](assistants/desk-intake.yaml) | files a request the person confirms, in their own name; conversations kept 30 days |
| Agent | [`agents/desk-clerk.yaml`](agents/desk-clerk.yaml) | one internal note per step of a purchase ticket, no memory |
| Template | [`templates/trica-purchases`](templates/trica-purchases/README.md) | the project for purchases and its two workflows |
| Evals | [`evals/`](evals/) | level 1 in CI, a conversation suite with injection cases, live cases |

## Testing

`tests/fake_trica_desk.py` serves the tool definitions of `tests/desk_tools.golden.json` with a small invented
dataset (`python3 tests/fake_trica_desk.py`). The golden file is **provisional** until trica publishes the one
`trica mcp tools --json` writes: replace it with that file as it is, keeping the `{"tools": [...]}` shape.

```sh
tranibor plugin validate plugins/trica
cd <core checkout> && uv sync --frozen
uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/trica/tests
```

The live cases of the clerk need a deployment with the connector `trica-desk` and seeded tickets; they have not
been run. No matrix case: a matrix case connects to a server its plugin runs.
