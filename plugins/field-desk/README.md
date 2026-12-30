# field-desk: the reference app

A phone app for a small business that visits its customers
([core ADR 0391](https://github.com/graalsystems/tranibor/blob/main/docs/adr/0391-an-app-is-a-plugin-content-the-platform-draws.md),
[guide](https://github.com/graalsystems/tranibor/blob/main/docs/plugins.md)). An agent drafts, a person presses
**Send**, and nothing leaves before that. It is made to be copied: rename it, change its words, sell it.

> **Needs a core that is not released yet** (apps, `phone.message`, `after_person`): `metadata.core` says
> `>=0.35.0`. 🧪 Proven with scripted agents and a fake mailbox: **no real model, mailbox, accounting software or
> telephone was tried.**

| Today | Reminders | Requests | New quote |
|:--|:--|:--|:--|
| ![Today](docs/today.png) | ![Reminders](docs/reminders.png) | ![Requests](docs/requests.png) | ![New quote](docs/new-quote.png) |

Made with `tranibor app preview plugins/field-desk`, in a browser window 390 pixels wide (`--width 390` draws a
screen's blocks, not its own page). The data is invented
([`examples/apps/field-desk.yaml`](examples/apps/field-desk.yaml)).

## What it does

| Workflow | Starts with | The person | Ends |
|:--|:--|:--|:--|
| `invoice-check` | the weekly schedule | nothing | one `reminder` per unpaid invoice |
| `reminder` | `invoice-check` | reads, corrects the address or the words, sends | sent, or not this time |
| `request` | a text message, a missed call, a mail | sends the drafted answer by the way it came | answered, or no answer |
| `quote` | a dictated note and photos | checks lines and total, sends | sent, or dropped |
| `visit` | the form on **Today** | confirms day and hour, sends | planned, or called off |

- **A send that fails, or whose outcome is unknown, is never tried again by itself.** The card says "May not have
  been sent"; the person looks, puts it back and presses Send again if they choose to.
- **No model writes an amount.** The quote's agent says what and how many and copies the line of your price list;
  a script reads the price on that line and adds up. A line without a price is said, never invented. The script
  cannot check that the copied line is in your list: the person does, the card shows the prices used.
- **No agent can send.** The one that reads invoices has one read tool; the others have none.

## Set it up

Install `accounting` (with a provider of the accounting profile), `mailbox` and `field-desk`, then add a customer
under **Apps**. What the installation asks for: the business's name, its `mailbox` connector (`send_message` set to
**after a person**), its `books` connector.

### For each customer: what a template cannot carry

1. **The knowledge base `field-desk-notes`**, served to the customer's project: the price list
   ([example](examples/knowledge/price-list.md)), where reminders go ([contacts](examples/knowledge/contacts.md))
   and how messages end ([about us](examples/knowledge/about-us.md)). Without it, invoice reading and quotes stop.
2. **The weekly reminders and the mail requests**: add [`examples/project-config.yaml`](examples/project-config.yaml)
   to the project's configuration, with the customer's time zone.
3. **A telephone** paired with the app, for text messages and missed calls.

> [!WARNING]
> **One price list per organisation.** The agents name one knowledge base, and a name is the organisation's: two
> customers of the same organisation would read the same prices and contacts. For a second customer, publish a copy
> of `quote-writer` and `invoice-reader` that names another base and pin it in that project, or give each customer
> their own organisation.

## Make it yours

Copy the folder, then:

| To change | Where |
|:--|:--|
| the name | `metadata.name` and `contents` in `plugin.yaml`; `apps/`, `templates/` file and folder names; `metadata.name` of the template and the app; `template:` of the app; `examples/apps/<app>.yaml` |
| the words on the screens | `apps/<app>.yaml`: titles, labels, and their French under `texts` (keyed by the English) |
| the icon and colour | `apps/<app>/icon.png` (square, 512 pixels or more); the colour is each customer's |
| how the agents write | `agents/*.yaml`, `instructions` |
| the rules of sending | the workflows; keep the two below |

**Keep:** a state that sends is entered by a person's decision only, and `on_fail` leads to `not_sent`; text
messages and mails have each their own sending state. `tests/test_template.py` checks the first one.

The names a screen uses (`fields.…`, `outputs.…`, state and transition ids) are the workflows'; `tranibor plugin
validate` says which one no longer exists.

[`apps/field-desk/new-quote.html`](apps/field-desk/new-quote.html) is the example of a page of your own: it draws
its screen's blocks, can reach nothing else, and hands every send to the platform's own confirmation. A page can
start work but cannot take photos or dictate: its big button opens the platform's form.

## What it does not do

- No PDF quote, no invoice, no payment, no legal text: add your own words where the business needs them.
- A reminder is proposed every week for as long as the invoice is unpaid; one nobody decides closes after six days.
- A mail's answer has the subject `Re: …` but is not tied to the thread.
- The hours of a visit are typed, not checked against a diary.

## Checks

```sh
tranibor plugin validate plugins/field-desk --profiles-from plugins
TRANIBOR_CORE=<core> uv run --project <core> pytest plugins/field-desk/tests
cp plugins/field-desk/e2e/test_*.py <core>/tests/e2e/ && cd <core> && \
  FIELD_DESK_PLUGIN_DIR=<this repo>/plugins/field-desk uv run pytest tests/e2e/test_field_desk_on_the_core_bench.py
```

Two warnings of `validate` are expected: the template ships no `field-desk-notes` (above). The level 2 eval cases
(`cases` in `evals/`, hostile messages included) call a real model: **none was run.**
