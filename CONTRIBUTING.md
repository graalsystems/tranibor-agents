# Contributing

## Layout

```
plugins/<name>/
  plugin.yaml          # kind: Plugin — name, version, core range, contents
  agents/*.yaml
  skills/<skill>/SKILL.md
  templates/<template>/manifest.yaml
  evals/*.yaml
  evals/matrix/*.yaml    # optional: cases of the core's eval matrix (`contents.matrix_cases`)
  procedures/*.md
  servers/<server>.yaml  # optional: an MCP server image and the operations it exposes
  server/                # optional: the server's source, built and signed by CI
  hosted/<agent>/        # optional: a coded agent's program (`runtime: hosted`), built and signed by CI
  docs/overview.md       # a profile plugin's page on the documentation site (not packed)
  README.md
```

## Rules

- **Everything in English**: code, docs, commit messages.
- **A published version is immutable.** Change something, bump `metadata.version`.
- **A server never asks for more than it needs.** Every tool it serves is declared in `operations`,
  with its access (`read` or `write`); a tool that is not declared is refused by the platform. A write
  a customer or the public can see carries `human_approval: true`.
- **A server declares the data class of what it reaches.** Every `servers/*.yaml` carries `data_class: public`,
  `internal` or `secret` (core ADR 0351), the class of the **most sensitive data the server can return**, judged by the
  nature of the system: human resources, payroll, recruiting, accounting, finance and purchasing are `secret`; tickets,
  repositories, deployment and infrastructure state, identity, monitoring, internal documents and team messaging are
  `internal`; publishing to public networks and reading public sources are `public`. An operation that reaches a
  higher class than its server carries its own `data_class`. It is a declaration, not a verdict: the organisation's
  administrator has the last word and can override it, in either direction. Adding or changing it is a descriptor
  change, so the plugin's version is bumped.
- **Fakes are mandatory.** A server runs without the real system (a fake mode) so its tests and the
  platform's demo need no account; a server that a matrix case connects to declares that mode in its
  `fake` ([below](#matrix-cases-and-a-servers-fake)).
- **No secret in the repository.** Configuration reaches a server through the platform's sealed secrets.
- **Every commit carries `Signed-off-by`** (`git commit -s`): the [DCO](DCO). Tranibor's own agents sign
  nothing, since a program cannot certify where a change comes from: the person who approves their pull
  request does. `scripts/check_sign_off.py` lets an unsigned commit through only when the platform's GitHub
  App opened the pull request and the commit is the platform's.
- **One identity per person, and no session link.** A known person commits under the single identity
  listed in `scripts/check_commit_identity.py` (`CANONICAL`); an assistant appears only as
  `Co-Authored-By: Claude <noreply@anthropic.com>`, without a model name; no `Claude-Session:` trailer
  or session link in a commit message or a pull request. The `dco` job refuses the rest; anyone else
  is welcome under their own name.

## Checks

Every pull request runs `tranibor plugin validate` and a reproducible `pack` on each plugin, the tests
of each server and of each hosted agent, the ServiceNow plugin's matrix cases played as the core's scripted eval matrix plays them
and judged by its case judge, the repository's own tests (`tests/`), the publication script's tests and
an offline dry run of it, gitleaks on the pull request's own commits (main's whole history on a push)
and the DCO. Every job that needs the core runs it at one commit, `TRANIBOR_REF` in `ci.yml` (the same
in `publish.yml`): move both together, to a release tag's commit.

## The former name, `choregos`

The core's ADR 0226 retires the former product name from every layer: each name gets its `tranibor` twin,
the core reads both for a window of two minor versions (0.30.x and 0.31.x) and writes the new one, and the
former goes in 0.32.0. Every plugin here requires core 0.30.0 or later, so:

- **write the new name wherever this repository owns the writer**: the plugin manifests' and the templates' workflows'
  `apiVersion: tranibor/v1`, the job command `tranibor-quant`, the run directory `.tranibor/` that the agents
  read the knowledge bases from, a server's package and command (`tranibor_*`, `tranibor-*`), the markers it
  writes. A template's own `policy.yaml` writes `apiVersion: tranibor/v1` too (the core's `Policy` takes it from
  0.30.0). A plugin whose shipped content changes gets a version bump and a line in its manifest's history;
- **read both for the window** wherever a party outside the repository may still send the former name: the
  platform's token (`TRANIBOR_SERVER_TOKEN` first, then `CHOREGOS_SERVER_TOKEN`), a header (`X-Tranibor-*`
  first, then `X-Choregos-*`), a label or a marker the core hands. Each such reader carries the comment
  `former name, read until 0.32.0 (ADR 0226)`, so the PR that removes the window finds it;
- **find what an earlier version wrote on a customer's system** (a work note's marker, a correlation id, a
  mailbox category, an extended property), so a replayed action finds it, and **never rename stored state in
  place**: what an administrator created from an earlier procedure (an integration user, a role, a system
  property, an application's name) keeps its name; the procedure gives a new install the new names;
- **keep what no core has renamed yet**: the OCI media types and the generated tool client `choregos_tools`
  (core 0.30.2 reads and generates no other), and the default anonymisation `seed` of the investment-research
  template, an input to a hash;
- the former import name and command of a server (`choregos_servicenow`, `choregos-servicenow`, and the
  Microsoft 365 ones) stay as aliases until the plugin requires a core past the window (0.32.0).

`tests/test_former_name.py` holds it: the former name may appear only in the files and lines its allowlist
names, each with its reason (a window's twin, stored state, a name no core has renamed, history). A new
occurrence anywhere else fails the job; a twin whose window has closed is removed from the code and from the
list together.

## Documentation of a connector

Every server ships a procedure (ADR 0067 of the core), declared in the plugin's `contents.procedures`:

- its `applies_to` is `{connector: mcp/<plugin>}` (or `mcp/<server>` when the server has its own name);
- the keys of its front matter `fields` are fields of the server's `config_schema`, and every entry of
  `secret_fields` is described there;
- it parses with the core's parser (`tranibor_core.procedures.parse`), as `tranibor plugin validate` does.

From core 0.28.2 (ADR 0215), the console shows it beside the form when the server is configured, and the
core's documentation site publishes it (its connector pages are generated from this repository's
procedures). The `templates` job
holds every server to it (`tests/test_procedures.py`, from a core checkout:
`uv run --frozen pytest -q -p no:cacheprovider <this repo>/tests`).

## Documentation of a profile and its providers

A profile plugin (ADR 0224 of the core: `contents.profiles`) runs no server, so it has no procedure. It ships
**`docs/overview.md`** instead, the page graal.systems publishes as the "Overview" of the profile's group, above
the setup pages of its providers: what the profile does, the agents, skills, templates and evals the plugin
brings, the providers, how to install the plugin and a provider, and how to run several providers or instances.
Its front matter is flat `key: value` lines (the site's importer reads no other YAML): `title`, `sidebar_label`
(the group's name), `description`, `profile` (`<plugin>/<name>@<version>`) and `provider_labels`
(`<provider plugin>: <name>; ...`, the name each provider page takes in the sidebar). Its links are absolute
(`https://`). `docs/` is not in `contents`, so it is not packed: the page changes without a new version.

The site groups the pages by profile from the servers' `implements`, not from this page. A provider plugin's
procedure opens "Before you start" with what it is: "This is the **<Product> provider** of the `<plugin>`
plugin", the profile it implements, and the plugins to install, the profile plugin first.
`tests/test_profile_docs.py` holds both: every profile plugin has its page, its labels name exactly the
implementations, and every implementation's procedure opens that way.

## Matrix cases and a server's fake

A plugin may ship cases of the core's eval matrix (graalsystems/tranibor#1372; `metadata.core` from
0.23.2, the first core whose schemas accept them): agent cases in the core's own format
(`tranibor_playbooks.evals.agents`; the core's runbook `docs/runbooks/live-eval-matrix.md`, "A plugin's
cases"), declared in the manifest:

```yaml
contents:
  servers: [servers/servicenow.yaml]
  matrix_cases:
    - evals/matrix/itsm-triage-similar-incidents.yaml
```

`tranibor plugin validate` checks what the matrix needs to find and play a case: a `task`, an `agent` the
plugin ships (or the case's own `agent_spec`), `tools_cells` among `mcp` and `scripts`, and each connector
that is a plugin's server written `plugin:<this plugin>/<server>` under the server's own name, since the
agent's tools are `<server>__<operation>`:

```yaml
connectors:
  servicenow: { kind: "plugin:servicenow/servicenow", scene: default }
```

The installer keeps the cases and never plays them. A server a case connects to declares how the platform
runs it on its fake:

```yaml
# servers/<server>.yaml
fake:
  env: {SERVICENOW_FAKE: "1"}   # what switches the server to its seeded fake instance
  scenes: [default]             # the scenes that fake serves (`default` when absent)
```

None of its variables may be `TRANIBOR_*`, `CHOREGOS_*` or one that `config_schema` or `secret_fields` reaches
(`validate` refuses both), so no administrator switches a server to its fake. The server must start on its
fake with exactly these variables plus the platform's token, `TRANIBOR_SERVER_TOKEN` (`CHOREGOS_SERVER_TOKEN` from a
core before the rename: a server reads both, `tests/test_server_token.py`), and nothing of its
configuration: that is how the platform starts it. During the rename's R4 window (core ADR 0176) the
server's Secret gives the token under both names (core S80-35); read `TRANIBOR_SERVER_TOKEN` first and fall back
to the former, since the core removes the former when the window closes.

How the core's matrix plays them:

- **Scripted cell** (the core's CI, `TRANIBOR_FAKES=1`): the matrix names a case `plugin:<plugin>/<file
  stem>` and loads it from the offline plugins (`TRANIBOR_PLUGINS_OFFLINE`, else the core's
  `plugins/offline/`). It reaches the case's server as the broker does, over MCP with a bearer token, on a
  fake registered for it in the process (`tranibor_adapters.fakes.plugin_servers.use_fake_plugin_server`):
  the core's CI registers a recording of the server's fake (`FakePluginServer`); without a registered fake
  the case is skipped, never failed. The server's declaration governs its tools: the declared operations
  only, their access, `human_approval` never lowered, the platform's arguments (`action_key`) filled on an
  executed write.
- **Live cell**: the eval organisation installs the plugin. Where the deployment sets
  `TRANIBOR_EVAL_FAKE_SCENES=1`, the platform runs beside the server an eval instance (the same image,
  `fake.env` and the platform's token, no configuration, no egress), and the matrix's seeding binds the
  connector nobody configured to it.

This repository plays its cases the scripted way (CI's `matrix` job):
`plugins/servicenow/server/tests/test_matrix_cases.py` points `TRANIBOR_PLUGINS_OFFLINE` (or its former name) at `plugins/`,
registers the server's own app on its fake (`build_app` with `fake.env` and the token, behind
`httpx.ASGITransport`), plays each case in each of its cells with the core's `eval_doors.play` and judges
it with the core's `judge`. From a core checkout, v0.23.2 or later:

```sh
cd <core checkout> && uv sync --frozen
PYTHONPATH=<this repo>/plugins/servicenow/server/src uv run --frozen pytest -q -p no:cacheprovider \
    <this repo>/plugins/servicenow/server/tests/test_matrix_cases.py
```

The core plays a published release's cases once its offline lock carries that release: a core maintainer
moves the lock with `uv run python -m tools.plugins.update_lock --plugin <plugin>@<version>`.

## Publishing

On every push to `main` (or a manual run on `main`), `.github/workflows/publish.yml` runs
`scripts/publish.py`. For each plugin whose `metadata.version` is not in the registry yet:

1. **Its servers.** A server whose `image` is the placeholder
   `ghcr.io/graalsystems/tranibor-agents/<image>@sha256:0000…0000` is built from `server/<server>/`
   (or `server/` when the plugin has one server), pushed as `<image>:<plugin version>` and signed.
   The image repository is the one the server file names; it must live under
   `ghcr.io/graalsystems/tranibor-agents/` and not be a plugin's name or `index`. An image already
   pinned to a real digest is used as it is.
   **Its hosted agents** likewise: an agent whose `runtime.source.ref` is the placeholder is built from
   `hosted/<agent slug>/`, pushed, signed and pinned in the packed agent. `plugins/vulnerability-coded` is
   the worked example.
2. **The digest goes into the packed descriptor, not into git.** The declared files are copied to a
   staging directory, the placeholder replaced there by the image's digest, and the copy is packed with
   the core's `tranibor plugin pack`. The core's format does not need the source to carry the digest:
   `pack` treats `image` as any other byte of the server file, and the content digest the index records
   is the packed archive's, which holds the real digest. The repository keeps the placeholder, which is
   never pullable, so nothing generated is committed back. Consequence: for a plugin with a server, the
   digest `tranibor plugin validate` prints on the tree is not the published one.
3. **The plugin.** ORAS pushes the archive as `ghcr.io/graalsystems/tranibor-agents/<plugin>:<version>`
   (one layer, `application/vnd.choregos.plugin.v1.tar+gzip`, the only media type the core reads, 0.30.0
   included); cosign signs its manifest digest.
4. **The index.** The published `ghcr.io/graalsystems/tranibor-agents/index` (tag `latest`, one
   layer `application/vnd.choregos.plugin-index.v1+yaml`, `apiVersion: tranibor/v1`, which a core reads from 0.30.0: every
   deployment reads the same index) is read, the new versions added — every
   version ever published stays listed, with its digest and `core` range — and it is pushed and signed.

Signatures are keyless, with the workflow's GitHub OIDC token: the identity is
`https://github.com/graalsystems/tranibor-agents/.github/workflows/publish.yml@refs/heads/main`, the
issuer `https://token.actions.githubusercontent.com`, as in the README's trust policy.

**A published version is immutable.** When `<plugin>:<version>` already exists, the published archive is
pulled and the tree — with the images the published version pins — must give the same content digest;
otherwise the run fails before anything is pushed: bump `metadata.version`. A change to a server's
or a hosted agent's source alone (`server/`, `hosted/`) is not part of the plugin's content, so it is not detected: bump the version
with it, or the new code never ships. A run that stopped half-way is safe to replay: an image tag
already pushed is reused, not rebuilt.

A new GHCR package is private until an organisation owner makes it public (package settings →
visibility); do it once for each new plugin, image and the index, or deployments cannot pull them.

To try the publication without a registry:

```sh
cd <core checkout> && uv sync --package tranibor-cli
uv run --package tranibor-cli python <this repo>/scripts/publish.py <this repo>/plugins \
    --registry ghcr.io/graalsystems/tranibor-agents --offline --work /tmp/publish
uv run --package tranibor-cli --with pytest pytest <this repo>/scripts/tests
```

## Checking a connector against the real service

A connector's tests run on a fake. A fake that answers differently from the service makes green tests and wrong
answers. `scripts/contract_check.py` compares them, by hand, for `boondmanager`, `lucca`, `microsoft-365` and
`pennylane`:

```bash
cd plugins/pennylane/server
PENNYLANE_API_TOKEN=... uv run python ../../../scripts/contract_check.py pennylane --record   # first time
PENNYLANE_API_TOKEN=... uv run python ../../../scripts/contract_check.py pennylane            # later
uv run pytest tests/test_contract.py                                                          # the fake
```

| Connector | Environment |
|:--|:--|
| `boondmanager` | `BOOND_BASE_URL`, `BOOND_CLIENT_TOKEN`, `BOOND_CLIENT_KEY`, `BOOND_CONTRACT_USER_TOKEN` (one person's API user token); each request counts against the daily quota |
| `lucca` | `LUCCA_BASE_URL`, `LUCCA_API_KEY` |
| `microsoft-365` | `M365_CONTRACT_TOKEN` (a delegated access token with the stage-3 permissions) |
| `pennylane` | `PENNYLANE_API_TOKEN` |

Only `GET` requests are sent. Only the names of the keys and the JSON types are kept, in
`plugins/<plugin>/server/contract/shapes.json`; no value is printed or written. Read that file before committing
it: this repository is public and a key can be a name your company chose. Without credentials the command says so
and sends nothing; until a recording exists the comparison with the fake is skipped.
