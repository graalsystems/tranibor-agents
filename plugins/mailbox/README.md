# mailbox plugin

A mailbox at any provider as a connector, by IMAP and SMTP with an application password
([core ADR 0395](https://github.com/graalsystems/tranibor/blob/main/docs/adr/0395-a-mailbox-is-a-connector-of-one-project-and-an-effect-can-carry-a-file.md)).

> **Needs core 0.34.13 or later** (mail ports, `messages`, file arguments, doubt). 🧪 Proven on its fakes only:
> **no real provider was tried**.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `mailbox` 0.1.0 |
| Server | [`servers/mailbox.yaml`](servers/mailbox.yaml), [`server/`](server) | five operations, `messages`, `egress.mail_fields`, its `fake` |
| Agent | [`agents/mail-reader.yaml`](agents/mail-reader.yaml), [`evals/`](evals) | reads a request that came by mail; no tool, sends nothing |
| Procedure | [`procedures/connector.mcp.mailbox.md`](procedures/connector.mcp.mailbox.md) | provider by provider |

## Use cases

- A request by mail opens a work item; the answer of the same person on the same thread joins it.
- A quote, approved, leaves from the business's own address with its PDF, in the thread of the request.
- A handled message is moved to another folder.

## Architecture

```
platform (mail pass, governed actions) --MCP + token--> server --IMAP 993 / SMTP 465 or 587 (TLS)--> provider
```

One pod per mailbox, no state kept on disk. The server resolves a host once per connection, refuses any address
that is not public, connects to the address it checked and verifies the certificate against the host's name.
On 587 it says nothing before `STARTTLS`.

| Operation | Access | What it does |
|:--|:--|:--|
| `list_messages` | read | messages after a uid, 50 at most, no text; `latest: true` gives the cursor alone |
| `read_message` | read | one message as plain text, attachments listed |
| `read_attachment` | read | one attachment in base64, 10 MiB at most |
| `send_message` | write | one plain-text message, at most one file, kept in the sent folder |
| `move_message` | write | one message to another folder |

Reading marks nothing as read. `send_message` and `move_message` carry no `human_approval` floor, so that a
partner may set `after_person`; their default is `approval`.

**Sending once.** The `Message-ID` is made from the action's key. It is looked for in the sent folder before
sending. A connection lost after the message was handed over answers **doubt**, and no retry sends it again.

**What a stranger wrote.** HTML becomes text without fetching anything; hidden elements are left out; quoted
history is cut and marked; charsets that lie are survived; 200 KiB at most. A message is marked `automatic`
(`Auto-Submitted`, `X-Auto-Response-Suppress`, `Precedence`, list headers, null return path, bounce report,
the mailbox's own address). When the message has an `Authentication-Results` header, its SPF, DKIM and DMARC
words end the text, **as the headers report them**: nothing here verifies them.

## What it does not do

- No OAuth: a mailbox of Microsoft, or any that refuses passwords, is not reached.
- No private mail server, no port 25, no clear text, no POP.
- No HTML, no several files, no copy or blind copy in a message sent.
- No search, no deletion, no marking.
- It cannot know a message was sent when the sent folder has no copy and the server restarted between the
  send and the copy: a retry in that window would send again.

## The fake

`MAILBOX_FAKE=1` serves thirty invented messages in memory (threads, an attachment, a broken encoding, a
newsletter, an automatic answer, a bounce, an injection attempt); nothing is dialled. The tests also run the
real IMAP and SMTP clients against in-process TLS servers over the same mailbox
(`server/tests/servers.py`): they are written from the protocols, not recorded from a provider.

```sh
tranibor plugin validate plugins/mailbox          # with a core that has ADR 0395
cd plugins/mailbox/server && uv sync --all-extras --dev && uv run pytest -q
```
