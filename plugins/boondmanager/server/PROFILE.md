# The BoondManager server: what it serves, and what it assumes

The server implements five profiles as they are: `time-billing/time-billing@1` (`plugins/time-billing/profiles/PROFILE.md`,
nineteen operations: the same names, arguments, errors and idempotence), since 0.2.0 `hr-admin/hr-admin@1`
(`plugins/hr-admin/profiles/PROFILE.md`, five read operations), since 0.6.0 `crm/crm@1`
(`plugins/crm/profiles/PROFILE.md`, nine reads and two writes), and since 0.7.0 `expenses/expenses@1`
(`plugins/expenses/profiles/PROFILE.md`, two reads and one write), and since 0.9.0 `purchases/purchases@1`
(`plugins/purchases/profiles/PROFILE.md`, three reads and two writes). `get_provider` is in the five, `list_absences`
in the first two: thirty-eight tools. This page holds only what those profiles cannot say about BoondManager: the call
ceiling, and every place the mapping is an assumption. **Where this page and the code differ, the code wins and this
page is a bug.**

## Calls

Every read is a `GET` on BoondManager's REST API (one call per page, and a few detail calls), every write a REST call
too: answers are always current, and every request counts against the ceiling.

- **The counter.** Every HTTP request to BoondManager is reserved against `daily_call_limit` (UTC day) before it
  is sent; past it the call answers `rate_limited` and nothing is sent. A 429 from BoondManager is `rate_limited`
  too, never retried. The form refuses a limit of 2,000 or more. The count is in the process: a restart restarts
  the day (the pod has no volume), so the default is 1000, half the budget. `GET /healthz` reports the day's
  count and limit.
- **A listing is narrowed by BoondManager, then checked here.** Measured on a production tenant (2026-12-18): a list
  endpoint has no `companyId`, `projectId` or `orderId` parameter (it is ignored and the whole table comes back); a
  reference in `keywords` selects the linked rows, `CSOC<company>`, `PRJ<project>`, `BDC<order>`, and an invoice
  belongs to its order's project and company too; references are ANDed; `states[]` keeps the rows in those codes, and a
  code the tenant does not declare is ignored. `list_projects` (client), `list_orders` (client, project, status),
  `list_invoices` (client, project, order, state, and the period's window) and the drafts of an order send them. Every
  filter is applied again on what comes back: a filter BoondManager drops costs calls, never a wrong answer. The related
  rows a listing needs are read by id when there are four or fewer of a kind, else the collection is walked.
- **A listing costs calls.** One page of up to 500 rows is one call; `list_expense_lines` adds one call per
  distinct report on the page to know whether a receipt is attached; a decision on an expense line walks
  `/expenses` to count the report's lines.
- **Authentication.** `X-Jwt-Client-Boondmanager`: an HS256 JWT over `{userToken, clientToken}` signed with the
  `clientKey`, built per request. The `clientToken` and `clientKey` are the organisation's; the `userToken` is the
  calling member's own, read per call from `X-Tranibor-Member-Secret-User-Token` (core ADR 0278), never configured.
  Without it a call that reaches BoondManager is `not linked` (nothing is sent or counted); there is no
  organisation-level user token and no fallback, because the platform sends nothing both for a call with no person
  and for a person who has set nothing. Tokens never appear in a log or an error.
- **Whose token it is (option `verify_member_identity`, off by default).** Nothing in the signature says that the
  `userToken` a member typed is their own. With the option on, the platform sends the address of the person the call
  is made for (`X-Tranibor-Member-Email`, core ADR 0339, declared by `member_email: true`); the server reads
  `GET /application/current-user` with the token, keeps only its `login` and `email1` (casefolded, under a digest of
  the token, for an hour) and refuses the call `not linked` when the person's address is neither. One counted call
  per token per hour. Measured on a production tenant (2026-12-20, read only, values never printed): `login` and
  `email1` are both addresses and equal, case ignored; the answer also holds the `userToken` itself, which the server
  never logs or returns. A tenant whose logins are not its people's addresses cannot use the option.
- **No redirect is followed, nothing is retried, and the server reaches only the host of `base_url`.**

## The HR profile (`hr-admin/hr-admin@1`)

Why: for a company whose absences and pay variables live in BoondManager, and whose Lucca account has no Absences
module and gets 403 on its variable items (Lucca then serves the directory only). Read only, no write, no `human_approval`. **Everything below was
measured by a nightly extraction of a production tenant (its resource, advantage, contract and absence reads), and the server was proved only on the simulator and a stubbed API: nothing here has run against a real
BoondManager.**

| Tool | From BoondManager | What it answers instead of a guess |
|:--|:--|:--|
| `list_pay_variables` | `GET /resources/{id}/advantages` (the tab "Avantages versés": one row per payment, dated, with its type, quantity and `costPaid`), one call per person | `state`: see below. Nothing is ever a salary |
| `list_absences` | `GET /absences` (the same read as time-billing's), plus the resource list for the work e-mail | `kind: parental` is `not_supported`; a sick leave carries dates and days only |
| `list_movements` | `GET /resources/{id}/administrative`, the contracts in `included`: their start and end dates | no `contract_type`, no `departure_category`: not served |
| `list_leave_balances` | nothing | always `not_supported` |
| `get_provider` | the settings | the same tool as time-billing's |

- **A pay variable is a paid advantage.** `kind` comes from the advantage type's NAME (its `reference` is an agency's
  own configuration number, the same integer means two things on two contracts: measured), by words: *prime*, *bonus*,
  *variable*, *13e*, *commission* a `bonus`; *avance*, *acompte*, *advance* a `bonus_advance`; *frais* a `flat_fee`;
  *indemnité*, *titre restaurant*, *repas*, *abonnement*, *transport*, *mutuelle*, *forfait*... an `allowance`;
  anything else `other`. This is a heuristic on a tenant's own labels: the administrator's `pay_kinds` map (type name to
  kind, any case) wins, and is the way to correct it. `amount` is `costPaid` as written (two decimals, more only when
  the value has them), `currency` is the code mapped as everywhere (0 is EUR, another code is `not_supported` and
  fails the listing rather than being guessed), `quantity` is the advantage's quantity with `unit: units`, `label` is
  the type's name with any IBAN-shaped text replaced by `[redacted]`. `id` is `<person id>:<advantage id>`, and the
  period is the month of the advantage's date: an advantage with no date belongs to no period and is not listed.
- **`state` is `draft`, always, and a `state` filter is `not_supported`.** BoondManager has no state on a paid
  advantage (hr-admin finding tranibor-agents#109 says the same of Lucca), and the profile still requires one. `draft`
  is the profile's most cautious value; here it only means "BoondManager does not say", not "not final in
  BoondManager". An agent must not treat it as a fact about payroll.
- **No salary, ever.** The contract in `included` carries `monthlySalary`, a daily cost, a charge factor and a
  classification in production. `hr.contract_span` keeps the two dates and drops the rest on the spot; the closed
  output shapes cannot carry anything else; `clean_output` is the last lock: a field named like a salary, a gross or net
  amount or a contract's pay makes the answer a `backend_error` (a defect is loud, never dropped), a bank-named key is
  dropped and an IBAN-shaped text is redacted. No bank detail is read, and one in an argument is refused before any tool
  runs, as for the other tools.
- **Movements are employments, not contracts.** A contract that starts the day after the previous one ends (or inside
  it) continues it: one `arrival` on the first day of an employment, one `departure` on the last day when it has one
  (`endDate` taken as the effective date; an empty one is a running contract). A contract with no start date dates no
  movement. A person who leaves and comes back has two arrivals and one departure. A resource with no contract (a
  freelancer, typically) has no movement.
- **Absences overlap the range.** `from` and `to` keep the absences that overlap the range, as the HR profile says
  (time-billing said "by start date"; the two profiles define the same tool differently, and a server can serve only
  one reading, so it follows the explicit one; a caller of time-billing's `list_absences` therefore also gets an
  absence that began before `from`). `email` is exact and case-insensitive.
- **`parental` is never answered.** time-billing's closed `kind` has no `parental`, and the server's answer must fit
  both profiles, so a parental or maternity absence is served as `other` and asking for `kind: parental` is
  `not_supported`. Absence types are a tenant's own names, mapped by words as for time-billing.
- **Leave counters are not served.** that extraction proves no BoondManager route for a counter (accrued, taken,
  remaining); the absences are the only leave data it extracts. `list_leave_balances` checks its arguments, then
  answers `not_supported`, naming the leaves as what is served; it reads nothing.
- **What it costs.** There is no bulk route (`GET /advantages` is a 403 from the WAF, `GET /contracts` a 405), so
  `list_pay_variables` and `list_movements` each cost one call per person (the whole company without `person_id`: about
  365 calls in the measured tenant, plus one per extra page of a person's advantages), and `list_absences` adds the
  resource list (one call per 500). A scan is held 60 seconds, so the pages of one
  listing and the same people read again do not spend it twice; past that it is read again. It is held for the member whose
  token read it, never served to another. **Without `person_id`, a company whose headcount exceeds a quarter of
  `daily_call_limit` is `not_supported`**, after the one call that counts the people: one question must not spend the day.
  Give `person_id`.
- **A 403 is an error, not an empty month.** That extraction skips a person whose advantages answer 403 or
  404, to keep a nightly run alive. A payroll read cannot: a missing right read as "nothing was paid" is a falsehood. A
  404 on one person's advantages (no tab) skips that person; a 403 is `backend_error` naming the call and the API user's
  rights.

## The CRM profile (`crm/crm@1`)

Measured on a production tenant on 2026-12-18, read only, with the API access of a manager-level user:

| What | Measured | What the server does |
|:--|:--|:--|
| Narrowing | `keywords=CSOC<company>`, `CCON<contact>`, `AO<opportunity>` narrow contacts, opportunities and actions; `states[]` narrows companies and contacts; opportunities take **`opportunityStates[]`** (`states[]` is ignored there); actions take `actionTypes[]`; `period=created` (opportunities) and `period=started` (actions) with `startDate`/`endDate`. Repeated codes of one filter add up (`[]=1&[]=2` is the sum). | Every listing is narrowed by BoondManager; a page is one call. |
| Order | `sort=name` orders companies; actions `sort=startDate&order=desc`; opportunities come most recently created first by default; no sort tried on contacts held. | Contacts come in BoondManager's own order, which the profile allows. |
| Related names | A search answers the company, the contact and the account manager in `included`. | No extra call to name them. |
| Details | `/companies/{id}`, `/contacts/{id}` and `/opportunities/{id}` have no `state`; an opportunity's detail has its `description` but no amounts. | A record is read from its search row; the detail tells "does not exist" (`not_found`) from "hidden", and gives an opportunity's description. |
| Actions | One table for the actions of contacts, opportunities, candidates and resources (`dependsOn`); action kinds are declared per entity in the dictionary (`setting.action.<entity>`), with distinct codes. | Only actions on a contact or an opportunity are read: `actionTypes[]` is the kinds of those two, and each row is checked again. A candidate's or a resource's action never reaches an answer. |
| Dictionaries | Company, contact and opportunity states, and action kinds, are the tenant's own (labels and codes). | Answered as `{code, label}`, read once an hour (`/application/dictionary`, one call). |
| Contacts | A row holds `email1..3`, `phone1..2`, a civility, a town, social networks. | Only the name, the job title (`function`), the department and `email1` are mapped. |

An opportunity's `outcome`: BoondManager's own codes are 1 won and 2 lost, and that tenant keeps them; every other
stage is `open` unless `opportunity_outcomes` says otherwise (that tenant has a "postponed / abandoned" stage, which its
administrator lists as `abandoned`). The amounts are `turnoverEstimatedExcludingTax` and
`turnoverWeightedExcludingTax`, in the opportunity's currency. An opportunity's start date may be the word
`immediate`: no `start_date` then.

**The write, proved on a real tenant (2026-12-18, on a test contact).** `log_activity` sends `POST /actions` with
`typeOf`, `startDate` (the day at noon, Europe/Paris), `title`, `text` and the `dependsOn` relationship (the vendor
answers 422 without it), plus `company` for a contact; `delete_activity` sends `DELETE /actions/{id}`. On the
production tenant, one test contact: the action was created and read back with its type and its contact; a replay
with the same key created nothing and answered the same id (`created: false`); `delete_activity` deleted it, a second
call answered `deleted: false`, and the contact had no action left. The text ends with
`[tranibor-action:<digest>]`, a digest of the action key, which a replay looks for and `delete_activity` requires: a
person sees that last line in the action. Not tried on a real tenant: refusing to delete an action a person wrote
(stubbed answers only, so that no real action was put at risk).

## Writes

| Operation | BoondManager call | Notes |
|:--|:--|:--|
| `create_invoice_draft` | `POST /invoices?method=legacy`, then `PUT /invoices/{id}/information` | the information carries `tranibor-<hash of action_key>`, which lets a replay after a restart find the draft; if that second call fails the draft is deleted, so no orphan blocks the one-draft-per-period rule |
| `discard_invoice_draft` | `DELETE /invoices/{id}` | only a draft; the answer says `state: cancelled`, BoondManager keeps no such state |
| `validate_expense_line` | `POST /expenses-reports/{id}/validate` | `expectedValidator` is `validator_resource_id`, and without that setting the three expense decisions are `not_supported` and send nothing; BoondManager's validate takes no comment, so `comment` is not sent |
| `reject_expense_line` | `POST /expenses-reports/{id}/reject` | `reason` is the comment; `rejectTypeOf` is `correctionForPreviousValidator` |
| `reopen_expense_line` | `POST /expenses-reports/{id}/unvalidate` | only a validated report; a rejected or draft one is `not_supported` |

A draft invoice is created with no tax rate ids (`taxRates: []`): a tenant that requires one needs the mapping
extended. The server never issues, numbers, sends or pays an invoice.

## The expenses profile (`expenses/expenses@1`)

Why: a person's automation (core ADR 0334) reads card payments from the books and records them as lines of that
person's expense report; the person confirms the batch. **Everything below follows BoondManager's public OpenAPI
(`doc.boondmanager.com/api-externe`, read 2026-12-18) and was proved on a stand-in of its routes
(`tests/test_card_expenses_api.py`), on the BoondManager simulator from 0.14.0 (`boondmanager-mock`, whose routes
are written from the same OpenAPI; `tests/test_api_engine.py`) and on the fake: no call was made to a real
BoondManager.**

| Tool | BoondManager calls | Notes |
|:--|:--|:--|
| `list_expense_types` | `GET /resources/{id}` (its `agency`), `GET /agencies/{id}/activity-expenses` (`expenseTypes`) | `id` is the type's `reference`, `vat_rate` its `taxRate`; a type whose `state` is false is left out |
| `record_card_expenses` | the two above, `GET /resources/{id}/expenses-reports` (the report of the `term`), `POST /expenses-reports` when there is none, `GET /expenses-reports/{id}` just before writing, `PUT /expenses-reports/{id}` with the whole `actualExpenses`, `GET` after | 7 calls for lines added to an existing report, 4 when every line is already there |

- **A line is written once.** BoondManager's expense line has no reference field, so the line's id in its source is
  written FIRST in its title, `[source:<id>] <title>`, and the report's titles are read before any write: a marker
  that is there is `already_there`, whatever wrote it and whenever. First, so that a title BoondManager shortens
  loses the person's words, not the marker. The precedent is the draft invoice's `tranibor-action:<key>` in its
  information.
- **One report per person and month** (`422`, code 3804, otherwise). When the `POST` fails, the report another call
  made in between is looked for before the failure is answered. A new report is a draft (`savedAndNoValidation`).
- **The whole array is sent.** BoondManager has no route for one line: lines are the report's `actualExpenses`, set
  by `PUT /expenses-reports/{id}`, which the server assumes REPLACES the array. So the report is read again just
  before the write, every line it holds is sent back with its `id` and the fields the PUT schema takes (its
  `expenseType` by `reference`, its project, delivery and batch by `id`, its guests as read), then the new lines.
  The report is read after the write: a line it had that is gone or whose amount changed, or a receipt (`file`) that
  is gone, is a `backend_error` that names the lines, and every new marker must be there.
- **A new line**: `startDate`, `number` (the next after the report's highest), `title`, `amountIncludingTax`,
  `tax` (the `vat_amount`, when given), `currency` (the code mapped as everywhere; absent, BoondManager's default),
  `activityType: internal`, no project, delivery or batch, not rebilled, not kilometric, no receipt.
- **Only a draft report is written.** A report `waitingForValidation`, `validated`, `rejected` or `closed` is not
  changed: its new lines are `refused` (`report_submitted`, ...), the ones already there `already_there`.
- **Not proven, to check on a test person before use**: that the `PUT` replaces the array and keeps the lines sent
  back with their `id` (and their receipts, which the PUT schema cannot carry); the length a `title` may have (the
  OpenAPI does not say; the profile allows 200 characters plus the marker); that a line's `tax` is the VAT AMOUNT
  (the OpenAPI types it as a number; an expense type's `taxRate` is a rate, so it could be one too); the shape of a
  report read by `GET /resources/{id}/expenses-reports`; and receipts: `POST /documents` is not documented, so none is
  sent and the person attaches them in BoondManager.
- **Identity.** Like every call of this server, these are signed with the token of the person the call is made for. A
  scheduled run with no person (core ADR 0334 §3) cannot read the expense types; the write is played as the person
  who confirmed it.

## The purchases profile (`purchases/purchases@1`)

Why: the ADV team records the monthly card payments of each business card in a PURCHASE ("achat"), not in an
expense report. Each card has ONE purchase a year, `CB <entity> <initials> <year>`: type 41 ("management: expenses"),
`subscription` 1 (monthly), state 1 (validated), an agency, a supplier company and contact (an internal company), a
main manager, a monthly forecast excluding tax (e.g. 2000), a tax rate of 20, January 1 to December 31, a quantity of
12. BoondManager generated one payment per month when the purchase was created, each scheduled (`state` 3) at the
forecast, no number, no file. When a month is done, its payment gets: both amounts the month's total including tax
(`taxRates` [0]), `number` `NA`, `state` 2 ("paid, complete file") or 5 ("paid, invoice to retrieve") when a receipt is
missing, `performedDate` the day it is done, and ONE PDF named like `CB <entity> <initials>--YYYY.MM-<total> Eur.pdf`.
Some months have a second payment a person added. **What is above was READ on a production tenant (2026-12-21, read
only). The writes below were not run against it.**

| Tool | BoondManager calls | Notes |
|:--|:--|:--|
| `get_purchase_settings` | `GET /application/dictionary` (cached an hour), `GET /agencies` | `setting.state.payment`, `setting.state.purchase`, `setting.typeOf.purchase`, `setting.paymentMethod`, each `{id, value}` |
| `list_card_purchases` | the dictionary, `GET /purchases?keywords=<prefix>`, `GET /purchases/{id}/information` for each title of the year, `GET /purchases/{id}/payments` for each purchase of the page, `GET /payments/{id}` for each payment of `month` (of every month without it) whose row has no comments | the year is the title's trailing year, else `startDate`, else `date`; with `month`, about 4 calls a card |
| `open_card_purchase` | the dictionary, `GET /purchases?keywords=<title>`, `GET /purchases/{id}/information` (the model), `POST /purchases`, `GET /purchases/{id}/payments` | 5 calls; 3 when the title is there |
| `record_card_month` | the dictionary, `GET /purchases/{id}/information`, `GET /purchases/{id}/payments`, `GET /payments/{id}` for the month's payments, `PUT /payments/{id}` (or `POST /payments`), `GET /payments/{id}`, `POST /documents`, `GET /payments/{id}` | about 8 calls; 4 when the month is already there |

- **Which payment.** The payments of the month are those whose `startDate` (else `date`) falls in it. One with the
  marker `[tranibor-action:<digest>]` in its `informationComments` means the month is recorded: `already_there`,
  nothing written, whoever's key it was. Otherwise the server takes one a person has not filled in (no `number`, no
  file), a scheduled (3) or forecast (0) one first, then by date and id. When every payment of the month was filled
  in by hand, the answer is `refused` (`manual_entry`, a sentence in French for the ADV team) unless `replace_manual`.
  When the month has no payment, one is created on the purchase, its `date`, `startDate`, `expectedDate` the first day
  of the month and its `endDate` the last.
- **What is written**, in ONE `PUT /payments/{id}` (`{data: {id, type: payment, attributes}}`): `state`,
  `paymentMethod` 3, `amountExcludingTax` and `amountIncludingTax` (with `amounts: incl_tax_only`, both the total
  including tax and `taxRates: [0]`; with `excl_and_incl`, the two totals and `taxRates` untouched), `number`,
  `performedDate` (today in Paris) and `informationComments`: a plain-text table (date, label, supplier, category,
  excl. tax, VAT, incl. tax, receipt yes/no, then the totals) and the marker. The payment is read back: no marker, a
  `backend_error`, and nothing is attached.
- **The document.** One PDF, written by the server itself (`pdf.py`: Courier, landscape A4, the same table, no
  dependency), sent as `POST /documents` multipart/form-data: `parentType=payment`, `parentId`, the file in the part
  `file` (the part names a third-party BoondManager client sends; not checked against a tenant). The payment
  is read back and must show one more file. A failed upload after the payment was written is a `backend_error` that
  says the month is recorded and the document must be attached by hand.
- **Opening a year** copies from the model: `typeOf`, `state`, `subscription`, `paymentMethod`, `taxRate`,
  `amountExcludingTax` (or `forecast_excl_tax`), and the relationships `agency`, `company`, `contact`,
  `mainManager`; it sets `title`, `date` and `startDate` January 1, `endDate` December 31, `quantity` 12 and the
  marker in `informationComments`. BoondManager is expected to generate the twelve payments, as it did for the
  purchases read; the answer lists what is there after the call.
- **Not proven, to check on a test purchase before use**: every body of `POST /purchases`, `POST /payments`, `PUT
  /payments/{id}` and `POST /documents` (the vendor's documentation lists these routes without their bodies); that a
  `PUT` with some attributes leaves the others as they were; that `informationComments` keeps a table of up to 200
  lines and its line breaks; that `taxRates: [0]` with both amounts equal is what BoondManager keeps; that the payments
  tab's rows carry no comments (the server reads the month's payments in detail either way); that a `POST /purchases`
  of a monthly subscription generates its payments; that `GET /purchases?keywords=` finds a purchase by its title;
  and the id `POST /documents` answers (the read-back counts the files whatever it is).
- **Identity.** Like every call of this server, these are signed with the token of the person the call is made for:
  the first real write must be made with the ADV team member's own token, on a test purchase.

## What BoondManager cannot serve

- **Deliveries.** `GET /deliveries` does not exist (405) and what BoondManager calls a delivery is a mission.
  `list_deliveries` answers `not_supported`.
- **Expense decisions are per report.** BoondManager validates a whole expenses report; the profile decides on a
  line. A report with one line is served; with several, the decision is `not_supported` and nothing is written. A
  line's id is `<report id>:<line number>`.
- **Orders.** `remaining_days`, `ordered_days` and `rates` are not served (BoondManager's order has amounts, not
  a day rate); `remaining_amount` is computed by the server as ordered minus invoiced.
- **Invoices.** A credit note's amounts are negative. `cancelled` is never returned (BoondManager deletes a draft).
- **Projects.** `list_projects` with `person_id` is `not_supported`.

## State codes (measured, and a setting)

The dictionaries `setting.state.invoice` and `setting.state.order` of a production tenant (2026-12-18) are the
defaults; `invoice_states` and `order_states` replace them for a tenant numbered otherwise.

| Code | Invoice (label on that tenant) | Profile | Order | Profile |
|:--|:--|:--|:--|:--|
| 0 | edited | `draft` | archived | `closed` |
| 1 | transmitted to the client | `issued` | current | `active` |
| 2 | unpaid | `issued` | | |
| 3 | paid | `paid` | | |
| 4 | followed up | `issued` | | |
| 6 | cancelled with a credit note | `cancelled` | | |
| 10 | pro forma | `draft` | | |

A code missing from the map makes the record `not_supported`, naming the setting. A draft this server creates is in
code 0, and only code 0 is discarded or counted as an order's draft: a pro forma is listed as `draft`, never deleted.

## Assumptions (to check on your tenant)

Dictionaries are per tenant. These codes are taken from BoondManager's usual configuration and from the
simulator, and are not proved against a real tenant: resource type 0 employee and 1 freelance; people are inactive when their state is in `inactive_resource_states`. A project is
`closed` once its end date is past. An invoice's `period` is its start month. Timesheet states map
`savedAndNoValidation` to `draft`, `waitingForValidation` to `submitted`, `validated`, `rejected`. The currency codes (0 EUR, 1 USD, 2 GBP, 3 CHF, 4 COP, 5 BRL, 6 MXN; another code is `not_supported`), the
invoice and order state codes and the narrowing filters above were measured on a real tenant (read only, 2026-12-18); the rest is
proved by the contract tests against the simulator (`boondmanager-mock` 0.13.0, which replays those measures).
