---
id: connector.mcp.mailbox
title: Connect a mailbox by IMAP and SMTP
applies_to:
  connector: mcp/mailbox
audience: org_admin
version: 1
reviewed: 2026-12-29
vendor_docs:
  - {title: "Google: create an app password", url: "https://support.google.com/accounts/answer/185833"}
  - {title: "Google Workspace: third-party email clients", url: "https://knowledge.workspace.google.com/admin/sync/set-up-gmail-with-a-third-party-email-client"}
  - {title: "Microsoft: Basic authentication in Exchange Online", url: "https://learn.microsoft.com/en-us/exchange/clients-and-mobile-in-exchange-online/deprecation-of-basic-authentication-exchange-online"}
  - {title: "Orange: third-party mail applications", url: "https://assistance.orange.fr/ordinateurs-peripheriques/installer-et-utiliser/l-utilisation-du-mail-et-services-associes/mail-orange/parametrer-la-boite-mail/mail-orange-comment-acceder-a-sa-boite-mail-orange-depuis-une-application-ou-un-logiciel-de-messagerie-non-fourni-par-orange_434630-964290"}
  - {title: "Free: mail server settings", url: "https://assistance.free.fr/articles/609"}
  - {title: "OVHcloud: MX Plan settings", url: "https://docs.ovhcloud.com/en/guides/web-cloud/email-and-collaborative-solutions/mx-plan/email-generalities"}
  - {title: "IONOS: mail server details", url: "https://www.ionos.com/help/email/general-topics/ionos-mail-server-details-for-imap-pop3-and-smtp/"}
egress:
  - the host of `imap` on port 993
  - the host of `smtp` on port 465 or 587
fields:
  address: The mailbox's own address, which it signs in with.
  imap: "`imaps://host`, from the table of your provider below."
  smtp: "`smtps://host` (465) or `smtp://host:587` (STARTTLS required)."
  folder: The folder read, INBOX unless you sort requests elsewhere.
  sent_folder: Empty unless sending answers that the folder does not exist.
  password: An application password where the provider has them, else the mailbox's password.
---

## Before you start

One connector is **one mailbox, reserved to one project**: give the connector to that project only, since a
mailbox is read for one. The platform reads new messages by itself, so the policy of `list_messages`,
`read_message` and `read_attachment` must stay `allowed` in that project. Sending is `approval`; a partner may
set `after_person` on it. The server needs a route to the two hosts on their mail ports; a private address is
refused. A plugin that brings a server waits for a second administrator's approval.

The password gives whoever holds it the whole mailbox: use a mailbox made for requests, not a person's own.

## At the provider

Each was read on the provider's own page on **2026-12-29**. **None was tried with a real account** by the
author of this page.

| Provider | `imap` | `smtp` | Password |
|:--|:--|:--|:--|
| Google (Gmail, Workspace) | `imaps://imap.gmail.com` | `smtps://smtp.gmail.com` (or `smtp://smtp.gmail.com:587`) | application password; needs 2-Step Verification |
| Microsoft (Outlook.com, Microsoft 365) | **not supported** | **not supported** | no password sign-in: OAuth only |
| Orange | `imaps://imap.orange.fr` | `smtps://smtp.orange.fr` | a dedicated password for mail applications |
| Free | `imaps://imap.free.fr` | `smtps://smtp.free.fr` (or `smtp://smtp.free.fr:587`) | the account's password: the page mentions no application password |
| OVHcloud (MX Plan) | `imaps://ssl0.ovh.net` | `smtps://ssl0.ovh.net` | the mailbox's password: the page mentions no application password |
| IONOS | `imaps://imap.ionos.com` | `smtps://smtp.ionos.com` (or `smtp://smtp.ionos.com:587`) | the mailbox's password: the page mentions no application password |

- **Google**: turn on 2-Step Verification, then create the password at myaccount.google.com/apppasswords and
  paste it without its spaces. The option is absent with security keys only, with Advanced Protection, and on
  some work or school accounts, where an administrator decides. Changing the account's password revokes it.
  IMAP is always on for a Gmail account (since January 2025).
- **Microsoft**: Exchange Online has Basic authentication disabled for IMAP in every tenant, application
  passwords included, and Outlook.com requires OAuth. This plugin signs in with a password only, so it does
  not reach those mailboxes: use the `microsoft-365` or `microsoft-365-desk` plugin.
- **Orange**: POP/IMAP access is off on new mailboxes: turn it on in the webmail's settings, then generate the
  dedicated password in the customer area, under "Connexion et Sécurité".
- **OVHcloud**: this is the MX Plan offer; Email Pro and Exchange have other hosts.
- **IONOS**: hosts differ by country's site; use the ones your own control panel shows.

## Permissions

The password opens the whole mailbox at the provider: it cannot be narrowed to a folder or to reading. In
Tranibor, `list_messages`, `read_message` and `read_attachment` are `allowed`, `send_message` and
`move_message` are `approval`.

## In Tranibor

Open **Connectors**, add the `mailbox` connector, fill the fields, seal the password, and reserve it to the
project. Then add a trigger with `connector: <its name>` to the project.

## Test it

1. Press **Test** on the connector: the tools are listed.
2. Ask for `list_messages` with `latest: true`: a `uid_validity` and a `latest_uid` come back.
3. Send a mail to the mailbox from elsewhere and check that the work item opens. The first pass reads nothing
   older than itself.
4. Send one message through an approved action to an address of your own, and check it is in the sent folder,
   **once**: some providers keep their own copy, and the server does not add a second one when it finds it.

## When it fails

| You see | What it means | What to do |
|:--|:--|:--|
| `the mailbox refused to sign in` | wrong password, or IMAP off | create a new application password, check the provider's setting |
| `resolves to a private or reserved address` | the host is not on the public internet | this plugin does not reach a private mail server |
| `offers no STARTTLS` | port 587 without encryption | use the provider's port 465 |
| `the certificate of ... is not trusted` | wrong host name, or a certificate of a private authority | use the name the provider publishes |
| `no folder named` | `folder` or `sent_folder` differs | type the folder's name as the mail program shows it |
| a send ends **in doubt** | the connection dropped after the message left | look in the sent folder and ask the recipient before sending again |

To revoke, delete the application password at the provider and the connector here.
