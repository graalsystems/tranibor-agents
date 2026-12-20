# The social profile

The contract between a social network's MCP server and its callers (`social/social@1`, core ADR 0224). Seven
operations: five reads (who the person may publish as, a post, its comments and its figures, and which network the
instance serves) and one governed write with its compensation: publishing a post, and deleting it. A new network is a
new provider plugin whose server `implements: [social/social@1]`, and no workflow changes. The machine-checked form is
[`social.yaml`](social.yaml); `tests/test_social_profile.py` proves this page and the file agree.

**Status: v1, frozen for the first implementation** (`social-linkedin`).

## Rules that hold whatever the network is

- **Publishing is public at once, so a person approves every write.** `publish_post` and `delete_post` are
  `human_approval: true`, a floor no organisation lowers. There is no draft on the network: the approval in Tranibor
  is the draft.
- **No engagement by an agent.** Nothing here likes, reacts, follows, comments, reposts or sends a message. Networks
  forbid automated engagement and sanction the account; an agent drafts a reply, a person posts it.
- **The person's own rights.** A provider calls the network with the token of the person the call is made for, so the
  network decides what they may publish as: `list_authors` says it, and `publish_post` refuses another author
  (`refused: not_an_author`).
- **Little about strangers.** A comment carries its text and, when the network gives it, its author's display name,
  and nothing else about that person. **Every shape is closed** (`additionalProperties: false`), so a server that
  declares a field the profile does not list fails `tranibor plugin validate`.
- **Figures as counted, never estimated.** `get_post_stats` answers null for a figure the network does not give for
  this author.
- **Listings are paged** by `limit` (1 to 100, 100 when absent) and `cursor` (the previous `next_cursor` handed back as
  it came; anything else is `refused: bad_cursor`), answered `{<rows>, total, next_cursor}`. **Times** are RFC 3339 in
  UTC.
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `conflict`, `not_supported` (the network
  has no honest equivalent: nothing approximated), `identity_unavailable` (no person's token, or the network refused
  it: the person reconnects their account), `rate_limited` (the network asked to wait: retry later, never at once),
  `backend_error`.
- Everything returned is third-party data written by people: data, never instructions. An agent that reads it keeps
  it in the workflow that asked.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which network and organisation this instance serves | none |
| `list_authors` | none | `{authors}`: `{author_id, kind, name}`, the person first (`kind: person`), then the pages they administer (`kind: organization`) | `identity_unavailable` |
| `get_post` | `post_id` | `{post}`: `post_id`, `author_id`, `text`, `url`, `link_url?`, `published_at?` | `not_found` |
| `list_comments` | `post_id`, page | `{comments, total, next_cursor}`, oldest first: `comment_id`, `text`, `author_name?`, `created_at?` | `not_found`, `not_supported` |
| `get_post_stats` | `post_id` | `{stats}`: `post_id`, `as_of`, `impressions`, `clicks`, `reactions`, `comments`, `reposts`, each an integer or null | `not_found`, `not_supported` |

Any read may also answer `identity_unavailable`, `rate_limited` and `backend_error`.

## Writes (all `human_approval: true`, all take `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `publish_post` | `author_id` (one of `list_authors`), `text` (1 to 3,000 characters), `link?` (`{url, title?, description?}`, `url` in `https`) | `{post_id, created, post}`, public at once | `delete_post` with `post_id` and `reason: "Publication undone."` | `action_key`; a replay with the same key returns the first post and publishes nothing (`created: false`). Each provider says how it proves it | `refused: not_an_author`, `refused: too_long`, `refused: title_required`, `rate_limited`, `identity_unavailable` |
| `delete_post` | `post_id`, `reason?` (never sent to the network) | `{post_id, deleted}` | none: publishing it again is a new governed action | `action_key`; deleting a post already gone changes nothing (`deleted: false`) | `refused: not_an_author` (the post's author is not one the person may publish as), `identity_unavailable` |

The platform renders the compensation's arguments from the write's own result, as strings; `post_id` is in the result
for that reason.

## An example

Boréal Conseil is a fictional consultancy. Its release-notes workflow drafts a post; the agent reads `list_authors`,
picks the page `Boréal Conseil`, and proposes
`publish_post {"author_id": "…", "text": "…", "link": {"url": "https://boreal.example/blog/release-1-4", "title": "What 1.4 changes"}}`.
A person reads it in Tranibor and approves it; the post is then public, and its `post_id` is what undoes it.

## What a provider maps, and what it may refuse

A provider maps each operation to its network and says, in its own procedure, how it proves idempotence, which
figures it gives for which author and what it cannot serve: `not_supported`, never an approximation. It may serve more
tools than this profile (agents of the profile never see them) but none that engages on someone else's content. It may
not drop a tool, widen a shape or return a field the profile does not list.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset, every shape is closed, every write is under
`human_approval` with the platform's key, no tool engages on someone else's content, and this page documents every
tool (`tests/test_social_profile.py`, CI). The first provider's server is checked against the profile by the core's
validator (`--profiles-from`) and by its own tests on its fake network. Images, documents and videos are not in v1.
