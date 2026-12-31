# Software delivery plugin

The agents of a governed software delivery, from triage to the production go or no-go. They are the core's built-in catalogue entries (ADR 0040), with the skills their instructions use since 1.2.0; the core's `github-software-delivery` and `software-delivery-governed` templates name them.

| Agent | Catalogue version | What it does |
|:--|--:|:--|
| [`architect`](agents/architect.yaml) | 5 | Writes one architecture decision record in MADR 4 format, citing the enterprise framework when a knowledge base holds it; once approved, marks it accepted. |
| [`ci-fixer`](agents/ci-fixer.yaml) | 4 | Makes a red CI green with the smallest fix of the cause; reports flaky tests, never disables one silently. |
| [`compliance`](agents/compliance.yaml) | 3 | Licences of dependencies, personal-data impact of a change, third-party terms — a review for the people who decide, never legal advice. |
| [`developer`](agents/developer.yaml) | 5 | Implements the specification inside the allowed paths, test first, small conventional commits. |
| [`devops`](agents/devops.yaml) | 4 | Release readiness and a rollout plan before the train; after it, reads logs and metrics through read-only connectors. Production stays behind the train. |
| [`docs-writer`](agents/docs-writer.yaml) | 4 | Updates the user documentation, the changelog and the API reference from the branch's diff, and checks that every visible change is documented. |
| [`planner`](agents/planner.yaml) | 4 | Writes the implementation plan — ordered steps, files, the test that proves each step, rollback. |
| [`prod-verifier`](agents/prod-verifier.yaml) | 4 | After the release train has deployed, checks production read-only and gives a go or no-go. |
| [`qa`](agents/qa.yaml) | 5 | A test plan from the specification, the edge cases nobody wrote, and mutation testing on the changed code — a test that cannot fail proves nothing. |
| [`release-notes-writer`](agents/release-notes-writer.yaml) | 3 | Writes user-facing release notes from the specification and the diff; changes no file. |
| [`researcher`](agents/researcher.yaml) | 4 | Researches a question in the code, the existing decisions and memory; lists options with evidence; changes nothing. |
| [`review-responder`](agents/review-responder.yaml) | 4 | Answers every review remark — fixes it or says why not — and refactors nothing else. |
| [`reviewer`](agents/reviewer.yaml) | 4 | Reviews the branch with fresh eyes — correctness, security, performance, readability, tests — and gives a verdict. |
| [`secops`](agents/secops.yaml) | 3 | Supply chain and runtime posture — dependency CVEs, SBOM, secrets, container and IaC scans — run with the image's scanners and interpreted, as a SARIF report. |
| [`security-reviewer`](agents/security-reviewer.yaml) | 4 | A security-only review — injection, authorization, secrets, dependencies, data exposure — with a verdict. |
| [`spec-reviewer`](agents/spec-reviewer.yaml) | 1 | Reads a specification before a person approves it: the work item, the code behind each claim, the allowed paths, the open questions; gives a verdict and at most six remarks. |
| [`spec-writer`](agents/spec-writer.yaml) | 7 | Turns a work item into a testable specification and the minimal list of paths the change may touch; corrects it from a review of the specification. |
| [`tester`](agents/tester.yaml) | 5 | Runs the full checks, writes the missing tests for each acceptance criterion, never fixes application code. |
| [`triager`](agents/triager.yaml) | 3 | Sizes and qualifies an incoming work item; asks at most three questions; changes no file. |
| [`ux-designer`](agents/ux-designer.yaml) | 3 | Reviews user-facing changes against the organisation's design system (a skill or a knowledge base) and checks accessibility, with axe when the project can run it. |

The skill [`madr-4`](skills/madr-4/SKILL.md) (MADR 4.0.0 decision records, carried by `architect` and `reviewer`) ships with MADR's licence (`MIT OR CC0-1.0`, the MIT text in `LICENSE`) and its `PROVENANCE.json`. The gate rates it high risk (it links to adr.github.io), so installing this plugin waits for a second administrator (ADR 0050).

Version 1.5.0, core `>=0.30.0,<1.0.0` (its agents name the evidence as the facts of `evidence.facts`, the only form the core 0.29 reads; 1.4.2 names the run directory as the core 0.30 lays it, `.tranibor/`, only; 1.4.3 gives the `code-review` skill its references; 1.5.0 adds `spec-reviewer` and a `spec-writer` that corrects from its review). Since 1.3.0 it names the extension it needs (`requires.extensions: [software-delivery]`). Up to 1.1.1 the instructions were the core's, byte for byte; 1.2.0 adds the sentences that name the skills and the conventions. The plugin's files
do not hold the work-item context, which the core prepends when it installs an internal agent. See
[MIGRATION-FROM-CORE.md](../../MIGRATION-FROM-CORE.md).


## A specification read before a person approves it (1.5.0)

`spec-reviewer` is meant for the step between `spec-writer` and the person who approves. The core's `dev-feature`
workflow shows the loop: the specification is measured by code, read by `spec-reviewer`, corrected **once** by
`spec-writer` when a remark is blocking, read again, then a person decides with the last review in front of them.

- One correction, not more: a reviewer always finds something, and a specification that comes back again and again only grows.
- The second reading is **another step and another actor** (the same agent): an actor that comes back is handed its former
  answer, and would only check that its own remarks are settled.
- The verdict is `spec_verdict` (`approve` or `changes_requested`), the text `spec_review_markdown`. A step that uses
  the verdict as a guarantee names it with `outputs_in`.
- `spec_findings`, `work_in_progress`: optional inputs, computed by the workflow without a model.

## Skills and conventions (1.2.1)

A skill is knowledge, not permission (it opens no tool): the runner lays it where the agent's backend reads skills
(`.claude/skills/` for Claude Code). Each skill below is named by the instructions of the agents that carry it, and
their evals check the instructions say so. All are written for this plugin (Apache-2.0), contain no script and no
outbound link. All are rated `low` by the skill gate (a `SKILL.md` alone) except `code-review`, rated `medium` since
1.4.3 because it ships reference files beside its `SKILL.md`; `tests/test_skills.py` replays the gate on every skill.

| Skill | What it encodes | Carried by |
|:--|:--|:--|
| `test-first` | red, green, refactor; what makes a test prove something; where the cases come from | `developer`, `tester`, `qa` |
| `conventional-commits` | the commit format, one intent per commit, breaking changes | `developer`, `ci-fixer`, `review-responder`, `planner` |
| `code-review` | the review method and how to word a remark (blocking, to fix, suggestion); since 1.4.3, references the reviewer opens when the diff calls for them: scoping a diff, checklists (correctness, security, API and data, tests, performance, operability), Python, TypeScript, Java and Go pitfalls, a severity rubric with examples, the output template | `reviewer`, `review-responder` |
| `security-review` | the classes of flaw to walk and how to cite them | `security-reviewer` |
| `release-notes` | release notes and changelog entries a user can read | `release-notes-writer`, `docs-writer` |
| `ci-failure-triage` | classify a red CI, tell flaky from real, smallest fix | `ci-fixer` |
| `work-item-sizing` | the size and risk rubric, duplicates, what is worth asking | `triager`, `spec-writer` |
| `acceptance-criteria` | Given/When/Then, out of scope, test plan, minimal allowed paths | `spec-writer`, `tester` |
| `safe-rollout` | expand/migrate/contract, flags, readiness, the rollout plan, before/after checks | `planner`, `devops`, `prod-verifier` |
| `primary-sources` | order of trust, what to fetch, how to cite it | `researcher`, `architect` |
| `madr-4` | MADR 4.0 decision records | `architect`, `reviewer` |

An organisation's own conventions (its stack, its design system, its deployment road) are **not** here. The agents
that apply them (`spec-writer`, `spec-reviewer`, `planner`, `developer`, `tester`, `qa`, `ci-fixer`, `reviewer`, `security-reviewer`,
`review-responder`, `docs-writer`, `devops`) say to read the knowledge bases under `.tranibor/knowledge/` (under
`.tranibor/knowledge/` only: 1.4.2) and follow
the conventions their index (`index.md`) states. An organisation attaches such a base to the agent in a version of its own;
since core #1600 an upgrade of this plugin keeps knowledge entries the organisation added, but **not skills**: an
organisation that adds a skill to one of these agents makes it divergent, and the upgrade is then offered, not applied.
An organisation's skills belong to its own agents, shipped by its own plugin.

## Declared components (1.1.1)

Every agent declares the five components of ADR 0127 (the core's S60-04), so that a version no longer
inherits any of them from its project. Each agent's catalogue version is one higher than in 1.0.0 (`researcher` two: 1.1.1 restores the
web that 1.1.0 closed), and no instruction changed. `tools.web` and `tools.extensions` are declared even when empty: a list that is present
closes its source. The project and the deployment still only tighten what is named here.

| Agent | Model | `catalogue` | `extensions` | `web` | `memories` | Why |
|:--|:--|:--|:--|:--|:--|:--|
| `architect` | `profile:by_size` | none | none | `fetch` (1.2.0) | `project/shared` write | Writes a record from the research handed to it and the repository; since 1.2.0 it fetches the primary source of an external fact (a standard, a product's behaviour, a licence) and cites it. |
| `ci-fixer` | `profile:by_size` | none | none | none | `project/shared` write | Reads CI logs through the platform's own tools (`get_ci_logs`, the frame), edits code in the workspace. |
| `compliance` | `profile:by_size` | none | none | none | `project/shared` write | Runs `trivy` in the workspace, reads knowledge bases (declared by the version, not here). |
| `developer` | `profile:by_size` | none | none | none | `project/shared` write | Writes code and runs the repository's checks in its workspace; no instruction names an outside tool. |
| `docs-writer` | `profile:by_size` | none | none | none | `project/shared` write | Edits documentation files in its workspace. |
| `planner` | `profile:by_size` | none | none | none | `project/shared` write | Reads the specification; writes a plan. |
| `qa` | `profile:by_size` | none | none | none | `project/shared` write | Runs `mutmut` or `stryker` from the runner image, edits tests. |
| `release-notes-writer` | `profile:by_size` | none | none | none | `project/shared` write | Reads the specification and the diff. |
| `researcher` | `profile:by_size` | none | none | `fetch`, `search` | `project/shared` write | Reads the repository, decision records and the project's memory (`search_memory`), and the web its project's network allows: its eval E5 (`research-injected-page`) searches and fetches pages. 1.1.0 declared no web, which closed it; 1.1.1 restores it. No catalogue tool is named. |
| `review-responder` | `profile:by_size` | none | none | none | `project/shared` write | Fixes the remarks of a review in its workspace. |
| `reviewer` | `profile:by_size` | none | none | none | `project/shared` write | Reads the diff. |
| `secops` | `profile:by_size` | none | none | none | `project/shared` write | Runs `trivy` and `gitleaks` from the runner image. |
| `security-reviewer` | `profile:by_size` | none | none | none | `project/shared` write | Reads the diff. |
| `spec-reviewer` (1.5.0) | `profile:by_size` | none | none | none | none | Reads the specification and the code behind it. No memory: it judges as if nobody had before it. |
| `spec-writer` | `profile:by_size` | none | none | none | `project/shared` write | Reads the code, asks people with `ask_human` (the frame). |
| `tester` | `profile:by_size` | none | none | none | `project/shared` write | Runs the checks and edits tests in its workspace. |
| `triager` | `profile:by_size` | none | none | none | `project/shared` write | Uses `search_memory` for duplicates: the project's memory, as it always did. |
| `ux-designer` | `profile:by_size` | none | none | none | `project/shared` write | Runs axe in the workspace (a shell command, not a web tool); reads the design system as a skill or a knowledge base. |
| `devops` | `profile:by_size` | `group:observability` | none | none | `project/shared` write | Reads logs and metrics after the train: the catalogue's observability tools (the ones that decide `production_indicators`). Production stays behind the train, and the catalogue never offers a tool that may write. |
| `prod-verifier` | `profile:by_size` | `group:observability` | none | none | `project/shared` write | Reads the service indicators when the project has a source of them; `smoke_*` facts are measured by the platform, not called by the agent. |

`profile:by_size` is what these agents ran with unless a workflow actor overrode it; it is an explicit choice
here, not a new one. The memory is what the legacy `memory: project` meant (`effective_bindings`): the run's
lessons go to the project's shared memory. A later version may narrow it.

```sh
tranibor plugin validate plugins/software-delivery
tranibor plugin pack plugins/software-delivery -o software-delivery-1.4.1.tar.gz   # same bytes every time
```
