# data-compute-lacydon plugin

Lacydon, the open-source core of the graal Data Platform, as the `compute` connector
of the [`data-compute`](../data-compute/README.md) plugin: the procedure an administrator follows, and nothing else.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `data-compute-lacydon` 0.1.0, requires `data-compute` |
| Procedure | [`procedures/connector.mcp.mcp.lacydon.md`](procedures/connector.mcp.mcp.lacydon.md) | `applies_to: {connector: mcp/mcp, preset: lacydon}`: the Application restricted to one project, its agent policy, the connector's fields, the tools to open |

**No server, no agent, no template.** Lacydon runs its own MCP server (streamable HTTP, a bearer token from the tenant's
Keycloak, `https://mcp.graal.systems/t/<tenant>/mcp` on a hosted tenant). Tranibor reaches it with its generic `mcp`
connector, authentication mode `oauth_client_credentials`: the platform fetches a token for the Application, keeps it
until shortly before it expires and fetches another when the server answers 401. The Application is restricted to one
project and given an agent policy that may hold a write for approval; the connector opens only the tools the
procedure lists (the reads, `create_job`, `run_job` and `cancel_run`) and never `decide_workflow_step`.

This plugin is why the split exists even without a profile: everything that does not depend on the platform stays in
`data-compute`; what is Lacydon's (its Application, its policy, its tool names and answers) is here.

```sh
tranibor plugin validate plugins/data-compute-lacydon
tranibor plugin pack plugins/data-compute-lacydon -o data-compute-lacydon-0.1.0.tar.gz   # same bytes every time
```

Not run against a live Lacydon or a live Keycloak: the procedure is written from Lacydon's documentation and tool
definitions (see its last section).
