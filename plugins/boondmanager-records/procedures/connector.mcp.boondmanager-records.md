---
id: connector.mcp.boondmanager-records
title: Connect BoondManager records
applies_to: {connector: mcp/boondmanager-records}
audience: org_admin
version: 1
reviewed: 2026-12-24
vendor_docs:
  - {title: "BoondManager API documentation", url: "https://doc.boondmanager.com/api-externe/"}
egress: []
values: []
fields:
  base_url: "`https://<your BoondManager host>/api`, without a trailing slash"
  client_token: "the organisation's clientToken (the API access)"
  client_key: "the organisation's clientKey (the API access)"
  writable_record_types: "the types to open to writing, such as `company,contact,opportunity`; empty, the connector only reads"
  allow_delete: "whether the records of those types may be deleted (false when empty)"
  daily_call_limit: "the most calls sent to BoondManager in a UTC day, 1 to 1999 (500 when empty)"
  daily_call_share_per_person: "optional, 1 to 100: the percentage of daily_call_limit one person may spend in a day"
  verify_member_identity: "whether a member's token must be their own (true when empty)"
---

## Before you start

- **Who will hold it.** Open the connector to the group that needs it, and to no one else: it reads commercial records,
  candidates and employees' work details.
- **Whose rights apply.** Each call is signed with the BoondManager API user token of the person it is made for, so they
  see and change what they can in BoondManager itself. A schedule or a trigger, made for no one, is `not linked`.
- **What it costs.** Every call counts against `daily_call_limit`, and BoondManager's own limit is shared with your other
  connectors and extractors: add them up. A page of a search is one call. A change of fifty records is about 150.
- **What it never serves** is listed in the plugin's README: pay, costs, margins, bank details, private data, contracts,
  absences, personnel notes. A free text may still quote one of them.

## At BoondManager

1. **An API access** (Administrator, Developer space, API / Sandbox:
   https://ui.boondmanager.com/administrator/developer/apisandbox) gives the `clientToken` and the `clientKey`. The one
   of the `boondmanager` connector works.
2. **Each member** copies their own `userToken` (user menu, My Boond account, API section:
   https://ui.boondmanager.com/boondmanager/my-account/settings) into Tranibor, My account. It is sealed and never shown
   again.
3. With `verify_member_identity`, the login or the first e-mail of each member's BoondManager user must be their Tranibor
   address.

## Permissions

Reads are allowed. The three writes always wait for the person: the card shows, record by record, the value before and
after. `delete_record` is declared destructive.

## In Tranibor

1. Catalogue, **Plugins**, `boondmanager-records`, **Configure**: `base_url`, `client_token`, `client_key`, and
   `daily_call_limit`. Leave `writable_record_types` empty for now.
2. Restrict the connector to your group, then open it to Ask if people will use it from there or from their own
   assistant.
3. Prove the reads (below), then list the types to open. Leave `allow_delete` off until somebody needs it: most types have
   an archived state.

## Test it

1. `describe_record_types`, then `search_records` on `company` with a name you know: the address and the three tokens
   are right.
2. In BoondManager, create a company nobody will mistake for a real one. Open `company` in `writable_record_types`.
3. Ask to change its town. The card reads `town: (empty) → …`; approve it, and look at the company in BoondManager: the
   town changed and nothing else did.
4. Do the same once for each type you open, on a test record, before any batch. Then try a batch of three.

## When it fails

- `not linked`: the person has not given their token, or gave a colleague's.
- `refused: the administrator … has not opened`: add the type to `writable_record_types`.
- `conflict: … somebody changed it`: read the record again and propose the change from its current value.
- `backend_error: … refused the call (403)`: the person has no right on that record in BoondManager.
- `rate_limited`: the day's budget is spent, or a batch would not fit in it. Nothing was sent. It starts again at 00:00
  UTC.
- `backend_error: … it ignored the filter`: BoondManager answered records the filter excludes. Search without it.
- `… did not answer … it may have been applied`: read the record before proposing the write again.
