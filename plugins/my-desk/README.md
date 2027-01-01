# my-desk plugin

An app a member installs **for themselves**: their next meetings, each with a short brief, and their mails, each with
an answer to send. It works with their own Microsoft 365 account; nobody else reads it.

> **Needs core 0.34.13 or later** (apps, ADR 0391; a need called as the person, ADR 0401) and
> `microsoft-365` 0.5.0. 🧪 Proven on invented data only: no real calendar or mailbox was read.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `my-desk` 0.1.0, requires `microsoft-365` |
| App | [`apps/my-desk.yaml`](apps/my-desk.yaml) | two screens, **Today** and **Mails**, in English and French |
| Template | [`templates/my-desk`](templates/my-desk/manifest.yaml) | four workflows, no schedule, no trigger |
| Agents | [`agents/`](agents), [`evals/`](evals) | `meeting-briefer` and `mail-answerer`: they read, they send nothing |
| Example data | [`examples/apps/my-desk.yaml`](examples/apps/my-desk.yaml) | for the preview, never packed |

```sh
tranibor plugin validate plugins/my-desk
tranibor app preview plugins/my-desk --language fr
```

## How a day goes

1. **Prepare my meetings**: the agent reads the calendar of the next three days and the recent mails with the people
   in each meeting. One card per meeting: why, where things stand, what to settle, what to have at hand.
2. **Draft my answers**: the agent reads the unread mails of the last three days, keeps those that expect an answer
   from the person, and drafts each. The card says what is asked and what to check first.
3. The person changes the answer, then presses **Send**, **Put in my drafts** or **No answer**.

## What it cannot do

- **Nothing starts by itself.** A read of somebody's own account has that person behind it, so each morning starts
  with a press, not with a schedule.
- It answers the sender only: no copy, no attachment, no new mail.
- Pressing **Draft my answers** twice before the first cards are decided drafts the same mails twice.
- It knows the calendar and the mailbox, nothing else: not the tickets, not the documents, not the chats.
- What it reads is kept in the person's own project: the briefs, what each mail asks, the answers.
- A mail is written by a stranger. The agents have no tool that writes, and what leaves is what the person was shown.
  The brief or the draft can still be wrong: that is what the press is for.
