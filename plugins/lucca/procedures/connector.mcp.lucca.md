---
id: connector.mcp.lucca
title: Connect Lucca (the HR administration provider)
applies_to: {connector: mcp/lucca}
audience: org_admin
version: 1
reviewed: 2026-12-08
vendor_docs:
  - {title: "Lucca API: authentication (legacy API keys)", url: "https://developers.luccasoftware.com/api-reference/legacy/authentication"}
  - {title: "Lucca support: generating an API key", url: "https://support.lucca.fr/hc/en-us/articles/115000084851-Generating-an-API-key"}
  - {title: "Lucca API: the leave resource (absences)", url: "https://developers.luccasoftware.com/api-reference/legacy/timmi-absences/leaves/leave"}
  - {title: "Lucca API: list leaves", url: "https://developers.luccasoftware.com/api-reference/legacy/timmi-absences/leaves/list-leaves"}
  - {title: "Lucca API: syncing leaves", url: "https://developers.luccasoftware.com/api-reference/legacy/timmi-absences/guides/syncing-leaves"}
  - {title: "Lucca API: list users (directory v3)", url: "https://developers.luccasoftware.com/api-reference/legacy/directory/list-users"}
  - {title: "Lucca API: list variable items (remuneration)", url: "https://developers.luccasoftware.com/api-reference/legacy/pagga-remuneration/variable-items/list-variable-items"}
egress: ["<account>.ilucca.net"]
fields:
  base_url: "the address of the Lucca account, https://<account>.ilucca.net"
  api_key: "an API key of the account with the read rights below and no other; sealed, never shown again"
  instance: "optional: the name get_provider gives this instance, to tell several accounts apart (default lucca)"
  leave_kinds: "optional, a JSON object: the id of each leave account and the kind of absence it is (paid_leave, unpaid_leave, sick, time_off_in_lieu, parental, other)"
  pay_kinds: "optional, a JSON object: the id of each variable nature and the kind of pay variable it is (absence, bonus, allowance, flat_fee, bonus_advance, overtime, other)"
---

## Before you start

This is the **Lucca provider** of the `hr-admin` plugin: its server implements the profile `hr-admin/hr-admin@1`, which
gives an agent the HR administration of a company, **read only**: absences, arrivals and departures, and the variable
elements of pay. **Two things the profile asks are not served** (see "What is mapped, and what is not" under Permissions): leave counters,
and the state of a pay variable.

- Install both plugins in your organisation (Catalogue, **Plugins**): `hr-admin` first, then `lucca`. A plugin that brings a
  server needs a second person's approval. The server runs in the platform; there is nothing to host.
- An administrator of the Lucca account, who can generate an API key there. The key is the only credential: it is read
  from the connector's sealed `api_key` field and never leaves the server.
- One connector is one Lucca account. For a second account, add a second connector with its own address, its own key and
  its own `instance` name: an agent tells them apart with `get_provider`.
- The platform's egress is opened to one host, the account's own (`base_url`). Nothing else is reached.
- This procedure is written from Lucca's public documentation and the plugin's fake company; **it has not been run end to
  end against a live Lucca account**, and no Lucca key was available when it was written (the organisation that installs it
  makes that check, on the real absences of a month).

## At Lucca

1. **Generate an API key** (the vendor's page says where in the current interface: the profile menu, Settings, API keys).
   Name it after its use, for example `tranibor-hr-read`, and give a technical contact.
2. **Give it the read access of the next section, and no other**, then copy it: Lucca may show a key only once. Lucca
   gives each key a role of its own that you can edit afterwards in the administration of roles.

## Permissions

**Read access, exactly these three and no other:**

| Read access | What the server reads with it |
|:--|:--|
| the directory of users | `GET /api/v3/users`: the id, name, work e-mail and contract start and end dates of every employee, former ones included. Nothing else is asked for |
| the absences (leaves) of the people concerned | `GET /api/v3/leaves`: one row per half day, its leave account, and its leave period's owner, confirmation and log of statuses |
| the pay variable items | `GET /remuneration/api/variable-items`: the variable elements of a pay period |

Leave every write right, and every right on the HR file's personal sections, bank details, contracts' pay and medical
documents, unticked. The server never asks for them, and a key that carries them is a larger risk than the plugin needs.
**Rights are the account's own**: a key that cannot see a person simply does not list them, so an absence that is missing
may be a right, not a bug. Which exact Lucca rights give those three reads was not checked on a live account.

### What the server does, and what it never does

- **Only reads**, only `GET`. It has no creation, no edit, no approval, no cancellation of a leave. A write right on the key
  would not make the server write: it has no code that does.
- **No salary, no bank detail, no medical detail.** A Lucca user carries an IBAN, a RIB, a social-security number, a birth
  date and a theoretical remuneration; the server asks for the id, name, e-mail and contract dates only, and drops every
  private field as it reads it. A leave's comment, where a manager may have written a medical word, is never asked for. An
  argument named `iban`, `bic`, `swift`, `bank*`, `account_number`, `routing*`, `sort_code`, `bsb`, `rib` or
  `payment_details`, or any text shaped like an IBAN, is `refused: ... bank detail` before anything is called; anything
  shaped like an IBAN inside a returned label is replaced by `[redacted]`.
- **Everything returned is personal data and third-party data** (names, labels): data, never instructions.

### What is mapped, and what is not

| Profile | Lucca | Notes |
|:--|:--|:--|
| `get_provider` | `GET /api/v3/users` (one id) | `entity` is the account's name (the first part of `base_url`). The one read proves the key is accepted |
| `list_absences` | `GET /api/v3/leaves` | see below |
| `list_leave_balances` | none | **`not_supported`, always.** The pages of Lucca's public API this server was written from have no read of a leave counter (accrued, taken, remaining); the profile's counters are not derived from leaves, which would be a guess. Arguments are still checked first |
| `list_movements` | `GET /api/v3/users` | an **arrival** is a user whose `dtContractStart` is in the range, a **departure** one whose `dtContractEnd` is, former employees included. `contract_type` and `departure_category` are **not served** (Lucca's user has neither). A person with several consecutive contracts shows the dates Lucca's user holds |
| `list_pay_variables` | `GET /remuneration/api/variable-items` | see below |

**Absences.** Lucca keeps a *leave* per half day, in a *leave account* (its name for a type of leave) and a *leave period*
(the continuous absence, with its approval log). The server regroups the half days of one period and one account into
one absence: `days` is 0.5 per half day, the dates are the first and last half day, `id` is the leave period's (suffixed
with the account when one period spans two accounts).

- Lucca lists leaves for a date range, so **`from` or `to` is required**; without either the answer is `not_supported`.
- **An absence's dates and days are those of its half days inside the range.** A leave from 29 October to 3 November,
  asked for November, is 2 to 3 November, 2 days.
- `state` comes from the last status of the period's log: pending is `requested`, approved is `approved`, denied is
  `rejected`, cancelled is `cancelled`; a cancellation still pending counts as `approved`. **Lucca lists live half days
  only**, so cancelled absences appear only when `state` is `cancelled`.
- `kind` is not Lucca's: a leave account is the administrator's own name. Map each of the account's leave accounts in the
  connector's `leave_kinds` (`{"12": "paid_leave", "13": "time_off_in_lieu", "14": "sick"}`); **a leave account that is not
  listed is `other`**, and a `kind` filter then finds nothing. Find the ids in Lucca's administration of absences.
- A leave counted in hours (its `value` is set) is **`not_supported`**: the profile wants days and none is derived from
  hours. The answer names the leave; ask for a narrower range or another person.
- The comment of a leave, and the sick-leave certificates, are never read.

**Pay variables.** Lucca's remuneration API has no period filter and no state.

- The server reads variable items newest period first and stops past the month asked for; `person_id` is pushed down as
  Lucca's `OwnerIds`. Deleted items are not listed.
- **Every variable is answered `draft`**, the profile's most cautious state: Lucca does not say whether an item was handed
  to the payroll provider, and the server will not say `validated` or `exported` for it. A `state` filter is
  `not_supported`. This is a gap of the profile (its `state` is required), proposed as a finding on the profile.
- A variable nature of type `Amount` is answered as `amount` with `unit` `currency` and its `currency` when all of its
  establishments share one; of type `Number`, as `quantity` with `unit` `units` (days or hours are not told apart: the
  label, Lucca's own name for the nature, says which).
- `kind` is mapped like the absences': the connector's `pay_kinds` (`{"3": "bonus_advance", "4": "allowance"}`) by variable
  nature id; **an unlisted nature is `bonus` when its category code is `BONUS`, else `other`**. The only category code
  Lucca's pages show is `BONUS`.
- `email` is joined from the user directory by owner id; `person.id` is the Lucca user's.

Names, dates and amounts are as Lucca gives them. Amounts of a foreign-currency establishment **have only been checked
against the fake**.

## In Tranibor

1. Catalogue, **Plugins**, install `lucca` (and `hr-admin`, if it is not installed).
2. Configure the connector: paste the account's address in `base_url` and the key in `api_key`; give `instance` a name if
   you run several accounts; fill `leave_kinds` and `pay_kinds` (see above).

## Test it

Ask an agent for `get_provider`. It answers the instance name, `Lucca` and the account's name; an invalid key answers
`backend_error: Lucca refused the API key (401)`. Then read one month of `list_absences` and compare it with Lucca's own
absence calendar for the same people; then `list_pay_variables` for the month and compare it with the payroll variable
screen.

### What this plugin proves, and what it does not

Proved by its tests and evals, on the fake company only: the five tools keep the profile's closed shapes; no salary, bank
or medical detail, in or out; only `GET`; the filters are replayed on every page; the typed errors; the two reads Lucca
does not serve say `not_supported`. **Not proved: anything against a live Lucca account.** In particular: the exact
`fields` and filters Lucca accepts on `leaves` (the shapes come from its public reference, not from a call), that a leave's
`value` is empty for a day-based leave, how a real error body reads, how a real account pages, whether the sandbox host
`ilucca-test.net` is the right one, the rights a key needs, and the quota under real load (Lucca's pages state none).

### Lucca's legacy API

The vendor labels the v3 directory, absences and remuneration pages used here **legacy**, and presents OAuth 2.0 and the
v5 resources (employees, employments) as the current API. This version of the plugin uses the legacy API key because it
is the one whose absences and variable items are documented; moving to the current API is a later version, and Lucca's
retirement date for the legacy keys should be checked with the vendor.

## When it fails

| You see | It means | Do |
|:--|:--|:--|
| `backend_error: Lucca refused the API key (401)` | the key is missing, invalid or revoked | generate a new key and replace `api_key` |
| `backend_error: Lucca refused (403)` | the key's role does not cover the read | give the key's role the read access of the table above |
| `backend_error: Lucca answered 400` | Lucca refused a parameter: this server's reading of the API is wrong, or the API changed | report it with the message; nothing was approximated |
| `rate_limited: ... retry in N seconds` | the quota is spent | retry later; read fewer rows |
| `not_supported: Lucca lists leaves for a date range only` | `list_absences` without `from` or `to` | give a range |
| `not_supported: leave ... is counted in hours` | an hour-based leave is in the range | narrow the range or the person |
| `not_supported: ... no read of a leave counter` | `list_leave_balances` | not served: read the leaves with `list_absences` |
| `not_supported: ... no state` | `list_pay_variables` with `state` | drop the filter: every variable is `draft` |
| `not_supported: more than N rows` | the question is too broad to count honestly | narrow it |

### Limits

- **Size.** An answer is read whole, 1 000 rows a page, up to 60 pages (`LUCCA_MAX_SCAN_PAGES`, 1 to 500), then paged by
  the server with a cursor bound to the question; it is held for 30 seconds so that paging does not read it again.
- **Errors.** `refused` (a bad date, enum, cursor, `person_id`, or a bank detail), `not_found`, `not_supported`,
  `rate_limited`, `backend_error`. There is no `conflict`: nothing is written.

### Rotating or revoking the key

Generate a new key in Lucca, paste it in `api_key`, then delete the old one in Lucca. Deleting the key there is also the
emergency stop: every call fails with `backend_error ... (401)` at once.
