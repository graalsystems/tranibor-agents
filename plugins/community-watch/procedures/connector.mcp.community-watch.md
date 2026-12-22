---
id: connector.mcp.community-watch
title: Connect the community watch (Hacker News and GitHub)
applies_to: {connector: mcp/community-watch}
audience: org_admin
version: 1
reviewed: 2026-12-20
vendor_docs:
  - {title: "Hacker News Search API (Algolia)", url: "https://hn.algolia.com/api"}
  - {title: "GitHub REST API: search issues and pull requests", url: "https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests"}
  - {title: "GitHub REST API: rate limits", url: "https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api"}
  - {title: "Managing your personal access tokens", url: "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens"}
egress: ["hn.algolia.com", "api.github.com"]
values: ["api_url", "org"]
fields:
  own_organisations: "optional: the organisation's own GitHub organisations, comma separated; mentions inside them are left out"
  github_token: "optional, sealed: a GitHub token that reads public repositories only; raises GitHub's limit to 5,000 calls an hour and enables the discussion search"
---

## Before you start

- The `community-watch` plugin installed in your organisation (Catalogue, **Plugins**). Its server runs in the
  platform; there is nothing to host. A plugin that brings a server needs a second person's approval.
- Nothing else is required: every source is public. Hacker News is read through Algolia's search API, which needs no
  account; GitHub is read through its public search and repository APIs.
- Decide whether to give a GitHub token. Without one, GitHub allows **60 calls an hour** for the whole server and
  does not search discussions (`kind: discussion` answers `refused: not_supported`). A daily watch of one project
  fits in 60 calls; a launch day with several terms and repositories may not.
- **Reddit is deliberately not a source.** Reddit's API needs a registered application, and Reddit's agreement for a
  commercial use. Watch Reddit by hand, or add a source the day that agreement exists.
- This procedure is written from the sources' documentation and the plugin's fake sources; it has not yet been run end
  to end against them.

## At GitHub

Only if you give a token; otherwise skip to Permissions.

1. GitHub, **Settings**, **Developer settings**, **Personal access tokens**, **Fine-grained tokens**, **Generate new
   token**: a name such as `community-watch`, an expiry your policy allows (note the date), **Repository access:
   Public repositories (read-only)**. No permission beyond that.
2. Copy the token once and hand it to the person who configures the connector, through your secret manager.

## Permissions

- Read only. The server has four tools, all `access: read`; none posts, replies, votes, stars or comments, on any
  source. The agent `community-watcher` drafts answers for a person to post under their own name.
- What it returns is written by strangers: titles, comments, issue bodies. It is trimmed (500 characters, HTML
  removed) and returned with the author's username only, as data.
- The GitHub token, when given, is a fine-grained personal access token with **Public repositories (read-only)** and
  no other permission, or a classic token with no scope. It is sealed by the platform and sent to `api.github.com` only.
- A source that asks to wait answers `rate_limited`; the server never retries it at once.

## In Tranibor

1. **Network bounds.** Allow `hn.algolia.com` and `api.github.com` in the organisation's network bounds.
2. **Configure the connector.** The plugin's install created the connector `community-watch`. Set its configuration
   (Connectors, `community-watch`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/community-watch`):

   ```yaml
   own_organisations: boreal-conseil,boreal-labs   # EVERY organisation of yours, a former name too
   github_token: <the token>              # optional, sealed
   ```

3. **Bind it.** The agent `community-watcher` needs the connector `community-watch`. Run it daily, or on a launch day
   every few hours, with the project's search terms, its repositories and the date of the last watch.

## Test it

1. Ask the agent for the last 7 days of mentions of your project's name: it calls `search_hacker_news` (stories,
   then comments) and `github_mentions`, and writes the report with its four sections.
2. Check that a mention inside one of `own_organisations` is not listed. A mention from a repository of your own that
   still shows means an organisation is missing from the list: a team's mocks, forks and older organisations name the
   product too, and the first live run found exactly that.
3. Ask for the figures of your repositories: `repository_signals` gives stars, forks, open issues and the latest
   release.
4. Without a token, ask for discussions: the answer is `refused: not_supported`, and the report says the watch did not
   cover them.

## When it fails

- **`rate_limited`** from `api.github.com`: the 60 calls of the hour are spent. Give a token, or watch less often.
- **`rate_limited`** from `hn.algolia.com`: Algolia asked to wait; the next run covers it.
- **`refused: bad_query`**: a term is shorter than 2 characters, longer than 100, or holds a double quote.
- **`refused: rejected`** from `api.github.com` with 422: GitHub refused the search; a term made of punctuation only
  does that.
- **`backend_error`**: the source did not answer, or not as expected. The report says the watch is incomplete.
