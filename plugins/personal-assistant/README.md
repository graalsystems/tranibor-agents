# Personal assistant plugin

For one person who runs Tranibor for themself, on their own computer: a **personal installation**, from the
core's plan for personal use (stream S87, record "a personal installation is one person's production"). You
write what you need; an agent turns it into a one-page brief you approve, then writes the deliverable, which
you accept or send back. It needs no server, no connector and no repository, so it runs on an installation
where nothing is configured yet.

## How a request goes

| Step | Who | What happens |
|:--|:--|:--|
| `t-brief` | agent `brief-writer` | writes the brief: the need, the expected deliverable, the acceptance criteria, what is out of scope, the sources; a size and a risk |
| `t-approve-brief` | you | approve it, or send it back with what to change (`t-brief-again` rewrites it with your reason) |
| `t-deliver` | agent `assistant` | writes the deliverable the brief asks for, citing its sources, and ends with a check against each criterion |
| `t-accept` | you | accept it (`done`), or send it back with a reason (the assistant answers it first) |

An agent that has a question asks you, and the request waits in **Needs you** until you answer or abandon it.
A decision you have not taken is reminded after three days; after two weeks it counts as sent back and the
agent writes again (the core's `default-request` waits three days). Nothing is written outside the platform:
the agents send no message, change no system and sign nothing; they say what you must do instead. Nor do they
reach the web: the template's policy allows no host and switches Claude Code's own web tools off, since a run
holds your subscription token. They work from your request, your answers and the project's knowledge bases.

## What you need

- A personal installation. The core is to seed this plugin into your personal space by itself (its story
  S87-31, not built yet); until then, or on any other installation, install `requests`, then
  `personal-assistant`, from the console (Catalogue → Plugins).
- The [`requests`](../requests) plugin, 1.1.4 or a later 1.x: the two agents are its own, named by reference.
  This plugin ships none.
- Your runner, signed in to Claude. Every agent step asks for the `claude-code` backend, the vendor's own
  Claude Code, which is the only way a run may use your own subscription (the core's record "a person's own
  subscription is used only by the vendor CLI on that person's runner"); the subscription stays on your
  computer. A deployment that does not allow `claude-code` refuses the step and says so, rather than run it
  on another backend.

The human steps are addressed to the group `owners`. On a personal installation you are its one member and
you answer them alone, each time freshly signed in, and the decision records it. On an organisation's
installation, a member of `owners` answers them.

## What is in it

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `personal-assistant` 0.1.0, core `>=0.30.0,<1.0.0`, requires `requests` `>=1.1.4,<2.0.0`, no server |
| Template | [`templates/personal-request`](templates/personal-request/manifest.yaml) | no connector, its own policy, one workflow |
| Policy | [`policy.yaml`](templates/personal-request/policy.yaml) | the core's `solo` preset, but no network host (`allow_domains: []`) and Claude Code's own web tools off (`builtin_web_tools: deny`) |
| Workflow | [`personal-request.yaml`](templates/personal-request/workflows/personal-request.yaml) | brief, approval, deliverable, acceptance |
| Eval cases | [`evals/cases.yaml`](templates/personal-request/evals/cases.yaml) | briefs and deliverables the workflow's gates accept or refuse |
| Tests | [`tests/`](tests) | played from a core checkout, as CI's `templates` job does |

Each agent step is held by `outputs_present`, and by `output_sections` on one phrase its agent is told to
write: the brief's **acceptance criteria**, the deliverable's **acceptance check**. A stage that misses it is
written again (twice at most), then the request waits for you.

```sh
tranibor plugin validate plugins/personal-assistant
cd <core checkout> && uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/personal-assistant/tests
```

- **Proves** (`tests/test_personal_request.py`, `tests/test_template_evals.py`, on the core `ci.yml` pins): the
  plugin loads with no server and no agent of its own; it requires `requests` in a range that admits the
  version beside it; every `apiVersion` it writes is `tranibor/v1`, the name the core keeps after 0.32.0; the
  template asks for no connector, no organisation connector, no step, no extension; the policy a project born of
  it gets allows no host, denies none and switches Claude Code's own web tools off, for each agent it names;
  the workflow has only agents and one group of people, no action, no job, no system step, and requires
  nothing but a tracker, a runtime and the gateway the core deduces for any agent; it names `brief-writer` and
  `assistant` with their roles and outputs; every agent step asks for `claude-code`, which neither agent
  contradicts; on the core's engine a request reaches `done` through the four steps, and a send-back reaches
  the agent with your reason; the deliverable is written only after `t-approve-brief` (a move back to `ready`
  is a send-back or a failure after it), and only your acceptance reaches `done`; each decision writes a wait
  of a week or more; the core's template conformance holds (on core 0.30.x, whose check holds a manifest to the
  former `apiVersion` its own templates carry, the same checks under the new name); each gate refuses at least
  one eval case; the suites of `requests` pass for both agents.
- **Does not prove**: that a personal installation seeds it, places its runs on your runner or uses your
  subscription (the core's S87-31, S87-18 and S87-32); that a subscription run reaches its provider's host,
  which the platform implies for that run (the core's S89-24), not this template; how the core reads a decision
  left unanswered (its interpreter, not played here); that a model writes a brief or a deliverable that passes
  the gates (no live eval here); that the `owners` group exists on an organisation's installation.
