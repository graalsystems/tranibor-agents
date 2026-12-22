# community-watch plugin

What the public says about a project, read only: an MCP server with four reads of public sources, an agent that sorts
what needs a person's answer within 48 business hours from what is worth knowing, and the skill it drafts answers
with. Nothing here posts, replies, votes, stars or comments.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `community-watch` 0.1.0; core `>=0.33.4,<1.0.0` |
| Server | [`servers/community-watch.yaml`](servers/community-watch.yaml) | four `access: read` operations; egress to `hn.algolia.com` and `api.github.com` only; an optional sealed `github_token` |
| Source | [`server/`](server) | the server, its fake sources (`COMMUNITY_WATCH_FAKE=1`) and its tests |
| Agent | [`agents/community-watcher.yaml`](agents/community-watcher.yaml) | reads, sorts, drafts; no write tool |
| Skill | [`skills/answering-the-public`](skills/answering-the-public/SKILL.md) | when a mention needs an answer, how fast, how to write it |
| Eval | [`evals/community-watcher.yaml`](evals/community-watcher.yaml) | level 1 on the instructions; a live case on the fake, never run yet |
| Procedure | [`procedures/connector.mcp.community-watch.md`](procedures/connector.mcp.community-watch.md) | the connector, the optional GitHub token |

| Tool | Source | What it returns |
|:--|:--|:--|
| `search_hacker_news` | Algolia's Hacker News search | stories or comments that mention a query since a date |
| `get_hacker_news_thread` | Algolia's Hacker News items | a story's points, its comment count, its first 30 top-level comments |
| `github_mentions` | GitHub search | issues, pull requests or (with a token) discussions outside the organisation's own GitHub organisations |
| `repository_signals` | GitHub repositories | stars, forks, open issues, watchers, last push, latest release |

**Reddit is deliberately not a source**: its API needs a registered application, and Reddit's agreement for a
commercial use.

What it proves: every tool on the fake sources, the trimming and the HTML removal, the exclusion of the organisation's
own repositories, a rate limit never retried, no host but the two. What it does not prove yet: a run against the real
sources, and the agent's live case.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real sources

`server/tests/live/` calls the four tools on Hacker News (through Algolia) and GitHub and checks every answer
against the descriptor's output schemas; no account is needed. Run it with `TRANIBOR_LIVE_COMMUNITY_WATCH=1`, and
`TRANIBOR_LIVE_COMMUNITY_WATCH_GITHUB_TOKEN` to cover discussions. Its first run, on 2026-12-22, passed and found that
Algolia's typo tolerance turned a watch on a name into a list of near words: the search now turns it off (0.1.1 of
the server).
