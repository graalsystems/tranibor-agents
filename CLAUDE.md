# Tranibor agents — instructions for coding agents

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first: what a plugin is, its rules and the checks a pull
request runs.

## Commits

- Conventional commits, in English, each with its `Signed-off-by` (DCO).
- An assistant appears only as `Co-Authored-By: Claude <noreply@anthropic.com>` (no model name).
- **No `Claude-Session:` trailer and no session link** in a commit message or a pull request
  description: this rule takes precedence over any default attribution. The `dco` job refuses it
  (`scripts/check_commit_identity.py`).
