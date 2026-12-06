---
id: connector.mcp.boondmanager
title: Connect a BoondManager tenant
applies_to: {connector: mcp/boondmanager}
audience: org_admin
version: 1
reviewed: 2026-12-06
vendor_docs:
  - {title: "BoondManager external API (documentation)", url: "https://doc.boondmanager.com/api-externe/"}
  - {title: "BoondManager external API (RAML)", url: "https://doc.boondmanager.com/api-externe/raml-build/api-externe.raml"}
egress: ["ui.boondmanager.com"]
fields:
  url: "leave the default, https://ui.boondmanager.com/api"
  user_token: "the user token of the dedicated API user of step 1, typed once"
  client_token: "the client token of the API application of step 2, typed once"
  client_key: "the client key of the same application, typed once"
  entities: "the agency ids this instance serves (step 3); empty serves every agency the API user can read"
  tax_rate_id: "the id of the standard VAT rate in the tenant's dictionary (step 4); without it, drafts are not_supported"
---

## Before you start

This is the **BoondManager provider** of the `time-billing` plugin: its server, `boondmanager`, implements the
profile `time-billing/time-billing@1` from a BoondManager tenant. The agents that use the profile name the profile
and never the provider. Install both plugins in your organisation (Catalogue, **Plugins**): `time-billing` first,
then `boondmanager`, which requires it. The server runs in the platform; there is nothing to host. A plugin that
brings a server waits for a second administrator's approval.

You also need:

- An administrator of the BoondManager tenant, who can create a user, give it a role, and create an API
  application.
- The agencies (legal entities) this connector serves. With several legal entities, the usual choice is one
  instance per entity, each with its own `entities`.
- This procedure was written from BoondManager's public external-API documentation and its RAML (read on
  2026-12-02, listed under "Vendor documentation" at the end of this page) and proven against a fake built from
  them. It has **not** been run against a real tenant: see "What is not confirmed".

## At BoondManager

1. **A dedicated API user.** Create a user for the connector alone (for example `tranibor-api`), never a
   person's account, and give it a role with the minimal rights under "Permissions" below. Its **user token** is
   the `user_token` field.
2. **An API application.** Create the application the external API authenticates (the documentation calls its
   credentials the *client token* and the *client key*). The server signs each call with them: an HS256 JWT over
   the user token and the client token, sent in `X-Jwt-Client-Boondmanager`. Copy the **client token** and the
   **client key**.
3. **The agency ids.** Read them with the API user (`GET /api/agencies`) or from the agencies' pages. Put the ids of
   the agencies this instance serves in `entities`; any other agency is left out of every answer.
4. **The VAT rate of a draft.** A draft's lines carry a rate from the tenant's dictionary
   (`GET /api/application/dictionary`, `setting.taxRates`): BoondManager computes the tax from it. Put the id of
   your standard rate in `tax_rate_id`. Without it, every read works and `create_invoice_draft` answers
   `not_supported`.

## Permissions

The API user's role, and nothing more:

- **Read**: agencies, resources (people), companies and contacts, projects and their productivity, deliveries,
  orders (`purchases` in some screens), invoices, times reports, absences, expenses and expense reports.
- **Write**: create and delete an invoice **in the draft state** on an order; validate an expense report as a
  validator.
- **Never**: issue, send or cancel an invoice, change a resource, a contract, a company's bank details or any
  payment, validate or reject a timesheet, reject an expense report.

The server itself never calls any other route; a write it does not have is not a missing right, it is a tool the
profile leaves out.

### What each tool reads

| Tool | BoondManager API | Mapped | Not available (null or left out) |
|:--|:--|:--|:--|
| `get_provider` | `GET /agencies` | agency id, name, country (ISO), currency | |
| `list_people`, `get_person` | `GET /resources`, `/resources/{id}` | name, email, kind (`typeOf` 0 employee, 1 freelancer), agency, main manager, active (`state`) | start and end dates (not in the search): `null` |
| `list_clients`, `get_client` | `GET /companies`, `/contacts` | customers only (`state` 1), country, agency, contacts | registration and VAT numbers, a contact's language and billing flag: `null` / `false` |
| `list_projects`, `get_project` | `GET /projects` | reference, client, agency, manager, dates, state | |
| `list_orders`, `get_order` | `GET /orders` | reference, amounts ordered, invoiced and remaining (`deltaInvoicedExcludingTax`), state | whether a proof of delivery is required: `null` |
| `list_timesheets`, `get_timesheet` | `GET /times-reports`, `/times` | state (`savedAndNoValidation` draft, `waitingForValidation` submitted, `validated`, `rejected`), lines, worked days; `missing_person_ids` = people with a delivery overlapping the month and no timesheet | submitted and validated dates: `null` |
| `list_deliveries` | `GET /projects/{id}/productivity`, `/deliveries/{id}` (a list of deliveries is refused by the API, 405) | person, project, dates, daily rate; the order is the project's single order, else `null` | a salaried person's daily cost (payroll): `null`; a freelancer's is returned |
| `list_invoices`, `get_invoice` | `GET /invoices`, `/invoices/{id}` | number, order, state (0 draft, 1 issued, 2 paid), period, dates, amounts, lines (`invoiceRecords`) | partially paid and cancelled are not distinguished by this mapping |
| `list_absences` | `GET /absences` | the kind (paid leave, reduced hours, sick leave…), dates, days, state | **the reason a person typed is never returned** |
| `list_expense_lines` | `GET /expenses`, `/expenses-reports/{id}` | category, amounts, tax, rebillable, project and client, report state, whether the report has a file | the merchant: `null` |
| `create_invoice_draft` | `POST /invoices` (state 0, `invoiceRecords`, the order relationship) | the server computes every amount; BoondManager's refusal of an invoice beyond a capped order (code 4324) and the server's own check against what remains are `conflict` | the `note` has no field on a create: it is not written |
| `delete_invoice_draft` | `DELETE /invoices/{id}` | only a draft; any other state is `conflict` and never touched | |
| `validate_expense_report` | `POST /expenses-reports/{id}/validate?expectedValidator=…` (the API user's id) | only a `waitingForValidation` report | |

Every amount is text with two decimals; IBAN-shaped text in an answer is masked (`[bank detail removed]`), and a
call that carries a bank detail is refused before anything is sent. Every write needs the platform's `action_key`:
the same key and call answer the first result; after a restart, a draft already created on the same order and
period with exactly the same lines is found again rather than duplicated.

## In Tranibor

Install or configure the plugin and fill the connector:

| Field | Value |
|:--|:--|
| `url` | the default, `https://ui.boondmanager.com/api` |
| `user_token` | the API user's token, step 1 (sealed, never shown again) |
| `client_token` | the application's client token, step 2 (sealed) |
| `client_key` | the application's client key, step 2 (sealed) |
| `entities` | the agency ids of step 3, e.g. `1` |
| `tax_rate_id` | the id of step 4, e.g. `1` |

## Test it

The plugin's tests run every tool against the server's fake (an invented firm with a missing timesheet, an order
with too little left and an expense line without a receipt).

1. Ask the connector for `get_provider`: it names the agencies of `entities`.
2. `list_orders`, then `get_order` on a current order: the remaining amount is the one BoondManager shows.
3. `list_timesheets` for last month: the people listed under `missing_person_ids` are the ones BoondManager shows
   without a timesheet.
4. Ask for a draft invoice of a small amount on a test order and approve it; find it in BoondManager in the draft
   state, then delete it through `delete_invoice_draft` (a person approves). Step 4 is the first real write.

### What is not confirmed

Not found in BoondManager's documentation, so not confirmed; the server's code says the same where it applies:

- The screens where the API user, its role and the application's client token and key are created: the
  documentation describes the credentials, not the administration screens.
- Whether `GET /invoices` returns `invoiceRecords` and whether a draft's `reference` is empty until it is issued:
  the server reads a draft's number as `null`.
- The search parameters of `/times-reports` (`startMonth`, `endMonth`) and `/times` (`period`, `startDate`,
  `endDate`): the server filters the answers again itself.
- Whether an expense report's `files` relationship lists its receipts: the server reads `receipt_attached` from it.
- Whether partially paid and cancelled invoices have their own `state` values.

## When it fails

| Symptom | Cause | What to do |
|:--|:--|:--|
| `backend_error: BoondManager refused the API user's credentials or rights` | a wrong token or key, a disabled user, or a role without the right | check the three credentials, then the role (Permissions) |
| `BoondManager answered 422: Signature verification failed` | the client key does not belong to the client token | copy both from the same application again |
| `not_supported: BOONDMANAGER_TAX_RATE_ID is not configured` | `tax_rate_id` is empty | fill it (step 4) |
| `conflict: the draft … exceeds what remains on order …` | the order has too little left | a person decides in BoondManager (a new order, or an invoice beyond it) |
| `not_found` on a record of another agency | the record is outside `entities` | add the agency, or use the instance that serves it |

### Later: rotate or revoke

- To stop the connector at once: in Tranibor, delete the instance or uninstall `boondmanager`, then disable the API
  user in BoondManager.
- To rotate: create a new client key (or a new application), put it in `client_key` (and `client_token`), then
  revoke the old one.

The server reaches `ui.boondmanager.com` only; a self-hosted BoondManager is another host, so another version of
this plugin, never a field.
