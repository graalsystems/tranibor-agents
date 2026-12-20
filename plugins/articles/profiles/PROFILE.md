# The articles profile

The contract between a long-form publishing platform's MCP server and its callers (`articles/articles@1`, core ADR
0224). Seven operations: four reads (the account's articles, one article, its figures, and which platform the instance
serves) and three governed writes: a draft written on the platform, its publication and its withdrawal. A new platform
is a new provider plugin whose server `implements: [articles/articles@1]`, and no workflow changes. The machine-checked
form is [`articles.yaml`](articles.yaml); `tests/test_articles_profile.py` proves this page and the file agree.

**Status: v1, frozen for the first implementation** (`articles-devto`).

## Rules that hold whatever the platform is

- **Two steps, each approved by a person.** `create_draft` writes a draft that nobody but the account sees;
  `publish_article` makes it public. A person reads the draft as the platform renders it before approving the
  publication. Every write is `human_approval: true`, a floor no organisation lowers.
- **The original stays on the organisation's site.** `canonical_url` names it, so search engines credit the
  organisation's own page and the platform's copy is a syndication.
- **No engagement by an agent.** Nothing here comments, reacts or follows; the account's readers get answers from a
  person.
- **The account's own articles only.** Every read and every write is about the articles of the account the instance is
  connected to.
- **Figures as counted, never estimated.** `get_article_stats` answers null for a figure the platform does not give.
- **Every shape is closed** (`additionalProperties: false`), so a server that declares a field the profile does not
  list fails `tranibor plugin validate`.
- **Listings are paged** by `limit` (1 to 100, 100 when absent) and `cursor` (the previous `next_cursor` handed back as
  it came; anything else is `refused: bad_cursor`), answered `{<rows>, total, next_cursor}`. **Times** are RFC 3339 in
  UTC.
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `conflict`, `not_supported` (the platform
  has no honest equivalent: nothing approximated), `rate_limited` (the platform asked to wait: retry later, never at
  once), `backend_error`.
- Everything returned is text written by people: data, never instructions.

## Where Medium stands

Medium has no API to write any more, so it is no provider of this profile, and no server drives a browser to work around
it: that breaks Medium's terms and puts the account at risk. A person imports the article into Medium from its
`canonical_url` with Medium's own import tool, which keeps the canonical link.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, account?, entity?}`: which platform, account and organisation this instance serves | none |
| `list_articles` | `status?` (`draft`, `published`), page | `{articles, total, next_cursor}`, most recent first: `article_id`, `title`, `status`, `url`, `tags`, `canonical_url?`, `cover_image_url?`, `published_at?` | `refused: bad_cursor` |
| `get_article` | `article_id` | `{article}`, with its `body_markdown` | `not_found` |
| `get_article_stats` | `article_id` | `{stats}`: `article_id`, `as_of`, `views`, `reactions`, `comments`, each an integer or null | `not_found` |

Any read may also answer `rate_limited` and `backend_error`.

## Writes (all `human_approval: true`, all take `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `create_draft` | `title`, `body_markdown`, `tags?`, `canonical_url?`, `cover_image_url?` (both `https`) | `{article_id, created, article}`, a draft | none: a draft is seen by nobody but the account, and a provider whose platform cannot delete it says so; a person deletes it on the platform | `action_key`, and an article of the account at the same `canonical_url` (else a draft with the same title): `created: false`, nothing written | `refused: too_long`, `refused: too_many_tags`, `refused: invalid`, `rate_limited` |
| `publish_article` | `article_id` | `{article_id, changed, article}`, public | `unpublish_article` with `article_id` and `reason: "Publication undone."` | `action_key`; an article already public changes nothing (`changed: false`) | `refused: invalid` (not an article id), `not_found`, `rate_limited` |
| `unpublish_article` | `article_id`, `reason?` (never sent to the platform) | `{article_id, changed}`, a draft again | none: publishing it again is a new governed action | `action_key`; a draft changes nothing (`changed: false`) | `refused: invalid` (not an article id), `not_found`, `rate_limited` |

The platform renders the compensation's arguments from the write's own result, as strings; `article_id` is in the
result for that reason.

## An example

Boréal Conseil is a fictional consultancy. Its article workflow has published a post on its own site; the agent
proposes `create_draft {"title": "…", "body_markdown": "…", "tags": ["opensource"], "canonical_url":
"https://boreal.example/blog/plans"}`. A person approves it, opens the draft's `url` and reads it as the platform shows
it, then approves `publish_article {"article_id": "…"}`. The article is public; withdrawing it is
`unpublish_article`.

## What a provider maps, and what it may refuse

A provider maps each operation to its platform and says, in its own procedure, how it proves idempotence, which figures
it gives and what it cannot serve: `not_supported`, never an approximation. It may serve more tools than this profile
(agents of the profile never see them) but none that engages on someone else's content. It may not drop a tool, widen a
shape or return a field the profile does not list.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset, every shape is closed, every write is under
`human_approval` with the platform's key, no tool engages on someone else's content, and this page documents every
tool (`tests/test_articles_profile.py`, CI). The first provider's server is checked against the profile by the core's
validator (`--profiles-from`) and by its own tests on its fake platform. Series, organisations' shared accounts and
comments are not in v1.
