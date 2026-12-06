---
id: connector.mcp.microsoft-365-desk
title: Connect an IT desk's shared mailbox and Teams channel
applies_to: {connector: mcp/microsoft-365-desk}
audience: org_admin
version: 4
reviewed: 2026-12-06
vendor_docs:
  - {title: "Register an application in Microsoft Entra ID", url: "https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app"}
  - {title: "Add and manage application credentials", url: "https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials"}
  - {title: "Role Based Access Control for Applications in Exchange Online", url: "https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac"}
  - {title: "Limiting application permissions to specific Exchange Online mailboxes", url: "https://learn.microsoft.com/en-us/graph/auth-limit-mailbox-access"}
  - {title: "Microsoft Graph permissions reference", url: "https://learn.microsoft.com/en-us/graph/permissions-reference"}
  - {title: "Obtain immutable identifiers for Outlook resources", url: "https://learn.microsoft.com/en-us/graph/outlook-immutable-id"}
  - {title: "Create an Azure Bot resource", url: "https://learn.microsoft.com/en-us/azure/bot-service/abs-quickstart"}
  - {title: "Authentication with the Bot Connector API", url: "https://learn.microsoft.com/en-us/azure/bot-service/rest-api/bot-framework-rest-connector-authentication"}
  - {title: "Resource-specific consent for Teams apps", url: "https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/rsc/resource-specific-consent"}
  - {title: "Teams app manifest schema", url: "https://learn.microsoft.com/en-us/microsoftteams/platform/resources/schema/manifest-schema"}
  - {title: "message: createForward", url: "https://learn.microsoft.com/en-us/graph/api/message-createforward"}
  - {title: "Overview of Selected permissions in OneDrive and SharePoint", url: "https://learn.microsoft.com/en-us/graph/permissions-selected-overview"}
  - {title: "Upload or replace the contents of a driveItem", url: "https://learn.microsoft.com/en-us/graph/api/driveitem-put-content"}
egress: ["graph.microsoft.com", "login.microsoftonline.com", "login.botframework.com", "smba.trafficmanager.net"]
values: ["plugin_webhook_url:microsoft-365-desk/desk"]
fields:
  tenant_id: "the Directory (tenant) ID of your Entra tenant"
  client_id: "the Application (client) ID of the application registered below (also the bot's Microsoft App ID)"
  client_secret: "a client secret of that application, typed once"
  mailbox: "the shared mailbox's address, e.g. it-desk@contoso.com; leave empty for Teams only"
  teams: "the channels the bot answers in, each {team_id, channel_id}; leave empty for mail only"
  bot_app_id: "empty, unless the bot is another application than client_id"
  bot_tenant_id: "empty for a single-tenant bot (the default for new bots: its token comes from tenant_id); botframework.com for a multi-tenant one"
  service_url: "leave the default, https://smba.trafficmanager.net/teams/"
  start_label: "the start label of the project that takes the requests, agent-ready by default"
  categories: "a finance mailbox only: the Outlook categories a message may be put in, e.g. Supplier invoice, Customer claim, Payment reminder, Other"
  forward_to: "a finance mailbox only: the only addresses a message may be forwarded to, e.g. the accounting system's supplier-invoice collection address"
  filing_drive_id: "a finance mailbox only: the drive id (b!…) of the document library attachments are filed into"
  filing_root: "the folder of that library under which every attachment is filed, Mailbox attachments by default"
---

## Before you start

- A Microsoft 365 tenant where you can register an application, someone who can grant admin consent, an
  Exchange administrator (for the mailbox scope), and, for Teams, an Azure subscription (the bot
  resource) and the owner of the team.
- The `microsoft-365-desk` plugin installed in your organisation (Catalogue, **Plugins**). Its server runs
  in the platform; there is nothing to host. A plugin that brings a server needs a second person's
  approval.
- A Tranibor core 0.28.0 or later: it forwards the bot's signed token to the server (ADR 0198).
- The desk's shared mailbox (for instance `it-desk@contoso.com`), and/or the Teams channel requests are
  asked in. Each channel is optional; at least one is configured.
- What the server answers: the requester, in the original thread (a reply to the mail, or a reply in the
  Teams thread). It never writes to another mailbox, and never posts outside the thread of a request.
- **A finance mailbox** (a sales administration or accounts payable box) uses three more settings, each
  optional: the categories a message may be put in, the addresses it may be forwarded to (the accounting
  system's collection address), and a SharePoint document library its attachments are filed into. A
  message that asks to change bank details is flagged as a fraud risk and never processed: the server
  refuses to reply to it, forward it or file its attachments, and masks every IBAN it reads.
- This procedure is written from Microsoft's documentation and the plugin's fake tenant; it has not yet
  been run end to end against a live tenant.

## At Microsoft

**The application (Entra admin center).**

1. Identity, Applications, App registrations, **New registration**: name `tranibor-desk`, **Accounts in
   this organizational directory only**, no redirect URI. Copy the **Application (client) ID** and the
   **Directory (tenant) ID**.
2. API permissions: remove `User.Read`. The server reads no profile.
3. Certificates & secrets, **New client secret**, with an expiry your policy allows (note the date: the
   desk stops when it expires). Copy its **Value** once into your secret manager.

**The shared mailbox, and no other (Exchange Online PowerShell).** The application must reach the desk's
mailbox only. Use **RBAC for Applications** (recommended). Its roles are the application's mail rights:
do **not** also grant the Microsoft Graph application permissions `Mail.ReadWrite` or `Mail.Send` in
Entra — an Entra grant is tenant-wide and adds to the scoped roles, so every mailbox would be reachable.

4. Connect with `Connect-ExchangeOnline`, then register the application's service principal in Exchange
   (the Object ID is the one of the application's **Enterprise application**, not of its registration):

   ```powershell
   New-ServicePrincipal -AppId <client id> -ObjectId <enterprise application object id> -DisplayName "Tranibor desk"
   New-ManagementScope -Name "Tranibor desk mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'it-desk@contoso.com'"
   New-ManagementRoleAssignment -App <client id> -Role "Application Mail.ReadWrite" -CustomResourceScope "Tranibor desk mailbox"
   New-ManagementRoleAssignment -App <client id> -Role "Application Mail.Send" -CustomResourceScope "Tranibor desk mailbox"
   ```

5. Check the scope: the desk's mailbox is in scope, a neighbour's is not.

   ```powershell
   Test-ServicePrincipalAuthorization -Identity <client id> -Resource it-desk@contoso.com
   Test-ServicePrincipalAuthorization -Identity <client id> -Resource someone.else@contoso.com
   ```

   The first answers `InScope: True` for both roles, the second `InScope: False`. Role assignments take
   up to an hour to apply.

   The older way, an **Application Access Policy**, also works: grant `Mail.ReadWrite` and `Mail.Send`
   as Microsoft Graph **application** permissions in Entra with admin consent, put the mailbox in a
   mail-enabled security group, then
   `New-ApplicationAccessPolicy -AppId <client id> -PolicyScopeGroupId <group address> -AccessRight RestrictAccess -Description "Tranibor desk"`
   and check with `Test-ApplicationAccessPolicy -Identity someone.else@contoso.com -AppId <client id>`
   (`Denied`). Microsoft is replacing these policies with RBAC for Applications.

**The bot (Azure portal), for Teams.**

6. Create an **Azure Bot** resource: type of app **Single Tenant**, creation type **Use existing app
   registration**, App ID the client id above, tenant your tenant. (A multi-tenant bot created earlier
   works too; set `bot_tenant_id` to `botframework.com`.)
7. Its Configuration: **Messaging endpoint** `{{plugin_webhook_url:microsoft-365-desk/desk}}`. Channels:
   add **Microsoft Teams**.

**The Teams app, for Teams.**

8. Build the app package from the plugin's repository (`teams/` is not part of the installed plugin):
   `python teams/build_app.py --client-id <client id> --developer "<your organisation>" --website
   https://<your site> -o it-desk.zip`. It fills the manifest's placeholders (refusing an id that is not a
   GUID, a site that is not `https://`, any placeholder left) and adds the two icons Teams asks for,
   `color.png` (192 × 192) and `outline.png` (32 × 32, white on transparent) — generated, unless you put
   your own beside the script. The manifest declares the bot (scope `team`) and one resource-specific permission,
   `ChannelMessage.Read.Group`: the application reads the messages of the teams the app is installed in,
   and nothing else.
9. Teams admin center: allow custom apps for the people who install it, and allow group owners to consent
   to resource-specific permissions (Microsoft Entra, Enterprise applications, Consent and permissions, or
   the Teams RSC settings). Upload the app (Teams apps, Manage apps, **Upload new app**), then the team's
   owner adds it to the team and accepts the permission.
10. The channel's ids: in Teams, the channel's **Get link to channel** gives `groupId=<team id>` and
    `19:…@thread.tacv2` (URL-decoded) as the channel id.

### A finance mailbox

Skip this part for an IT desk.

11. **Categories.** In Outlook on the web, open the shared mailbox, Settings, Mail, **Categories**, and
    create each category you will list in `categories` (for instance `Supplier invoice`, `Customer claim`,
    `Payment reminder`, `Other`), with a colour. A category the server sets that is not in that list still
    works, without a colour.
12. **The forward address.** In your accounting system, find the address that collects supplier invoices
    by mail. Add that address to `forward_to`; the server forwards to no other.
13. **The document library, and only it (Sites.Selected).** In Entra, the application's API permissions,
    add the Microsoft Graph **application** permission `Sites.Selected` and grant admin consent. On its own
    it opens no site. A SharePoint administrator then grants write access on the one finance site:

    ```powershell
    Grant-PnPAzureADAppSitePermission -AppId <client id> -DisplayName "Tranibor desk" -Site https://contoso.sharepoint.com/sites/finance -Permissions Write
    ```

    (or `POST /sites/{site id}/permissions` in Graph Explorer, with `roles: ["write"]` and the
    application as `grantedToIdentitiesV2`). Do not grant `Sites.ReadWrite.All` or `Files.ReadWrite.All`:
    those reach every site of the tenant.
14. **The library's drive id.** In Graph Explorer:
    `GET https://graph.microsoft.com/v1.0/sites/contoso.sharepoint.com:/sites/finance:/drives` and copy
    the `id` (`b!…`) of the library, usually **Documents**.

## Permissions

- **Mail, through RBAC for Applications**: `Application Mail.ReadWrite` (read the Inbox and a message's
  attachments, create a reply or forward draft, set categories and the plugin's extended properties) and
  `Application Mail.Send` (send that reply or forward), both scoped to the desk's mailbox. No Microsoft
  Graph mail permission is granted in Entra.
- **A finance mailbox's document library**: `Sites.Selected`, with write access granted on the finance
  site only. The server creates files under `filing_root` and never overwrites one.
- **Teams**: the resource-specific permission `ChannelMessage.Read.Group` of the Teams app, consented by
  the team's owner: the application reads the channel messages of that team only. The bot answers in a
  thread through the Bot Connector with its own token; it never reads chats nor other teams.
- What the server writes in the mailbox: a reply to the sender (`createReply`, `send`), the categories
  `Tranibor: <state>` and `Tranibor: Done` (a server before 0.1.3 wrote `Choregos: …`: those messages stay
  taken, and a state change moves them to the new category), and single-value extended properties (the
  plugin's property set
  `{793633a1-729c-497c-930e-276450befa92}`) holding the action key of each reply and Tranibor's status.
- In Tranibor, the server's descriptor is the floor: reads are allowed; `reply`, `set_category` and
  `file_attachment` are writes and wait for approval unless your organisation's policy decides otherwise;
  `forward` sends a message out of the organisation and **always** waits for a person's approval. The tracker writes (`tracker_*`) are the
  platform's own calls, audited, not approved one by one; `tracker_comment` writes nothing, so the
  platform's own comments never reach the requester.

## In Tranibor

1. Catalogue, **Plugins**, `microsoft-365-desk`, **Configure**.
2. `tenant_id`, `client_id` from step 1; `client_secret` from step 3 (sealed, shown once).
3. `mailbox`: the desk's address. `teams`: one `{team_id, channel_id}` per channel from step 10.
4. `bot_tenant_id`: leave it empty for a single-tenant bot (step 6): the bot gets its token from
   `tenant_id`. Type `botframework.com` for a multi-tenant bot. Leave `bot_app_id` empty when the bot is
   the same application.
5. Leave `service_url` at `https://smba.trafficmanager.net/teams/`: each verified activity names the
   service URL replies go to, and the server uses it; the default serves until the first one arrives. The
   server reaches `smba.trafficmanager.net` only; a sovereign cloud's Bot Connector (another host) needs a
   new version of the plugin, whose declaration lists that host.
6. Make the desk the tracker of a project (`plugin:microsoft-365-desk/desk`), whose start label is
   `start_label`.
7. A finance mailbox: `categories` from step 11, `forward_to` from step 12, `filing_drive_id` from step 14,
   and `filing_root` if `Mailbox attachments` does not suit you (a folder path, created on first filing).
   Two mailboxes (one per country, say) are two installations, each with its own settings.

## Test it

1. Press **Test** on the connector: the server answers and serves the eight tracker tools, `reply`,
   `list_attachments`, `set_category`, `forward` and `file_attachment`.
2. Send a mail to the desk's mailbox. Within the polling interval it appears on the project's board;
   in Outlook, the message gets the category `Tranibor: …` once Tranibor takes it.
3. Approve a `reply` of the agent: the sender receives an answer in the same conversation (`RE: …`), once,
   even if the action is replayed.
4. In the Teams channel, post a message that mentions the bot. It becomes a work item; the platform's
   webhook log shows the delivery verified.
5. Approve a reply: it appears in the thread, ending with `Ref: desk-…`.
6. Check the scope once more: `Test-ServicePrincipalAuthorization` for a neighbour's mailbox still answers
   `InScope: False`.
7. A finance mailbox: send it a test invoice with a PDF. Approve a `forward`: the collection address
   receives it, attachments included, once. File the PDF: it appears under `filing_root` in the library.
   Then send a mail that says "our bank details have changed": the item's `fields.fraud_signals` holds
   `bank_details_change`, and a forward of it is refused.

## When it fails

- `unauthorized: Entra refused the application's credentials`: a wrong client id or secret, or the secret
  expired.
- `forbidden: Microsoft Graph refused the application (ErrorAccessDenied)` on the mailbox: the RBAC role
  assignments are missing or not applied yet (up to an hour), or `mailbox` is not the scoped mailbox.
- Every Teams delivery answered `401`: the bot's messaging endpoint is not the webhook URL above, the
  bot's App ID is not `client_id` (or `bot_app_id`), or the platform is older than 0.28.0 and drops the
  `Authorization` header.
- A delivery verified but no work item: the channel is not in `teams`, the message does not mention the
  bot, or it mentions it and says nothing else.
- `forbidden` reading a Teams message: the Teams app is not installed in that team, or the owner did not
  consent to `ChannelMessage.Read.Group`.
- A Teams reply refused with `unauthorized` (Entra or the Bot Connector): `bot_tenant_id` does not match
  the bot's type. A single-tenant bot: leave it empty (or type your tenant id); a multi-tenant bot:
  `botframework.com`. The bot's type is the one chosen in step 6.
- A mail skipped by `tracker_list_candidates` (its `reason` says how many): its id is longer than a key
  allows. Answer it by hand.
- A mail that never becomes a work item: an automatic one (an `Auto-Submitted` header, an out-of-office
  reply, a delivery report), or a follow-up in a conversation the desk already took (a message of it is
  categorised `Tranibor: …`, or `Choregos: …` from a server before 0.1.3). Remove the category from the taken
  message to let the thread be taken again.
- A `reply` refused with `work_item_key`: the action has no work item, or belongs to another request than
  the one it answers; a fan-out child answers its parent's requester only.
- `refused: … asks to change bank details: it is flagged as a fraud risk`: the fraud rule, working. The
  message is never replied to, forwarded nor filed by the server; a person checks it with the sender, on a
  number already known (not one the message gives). A legitimate change is entered in the accounting
  system by a person, out of band.
- `forward` refused with "not an address this mailbox forwards to": add the address to `forward_to`.
- `forbidden` (`accessDenied`) filing an attachment: `Sites.Selected` is not consented, or write access was
  not granted on the site of `filing_drive_id`. `refused: another file is already filed as …`: a different
  file of the same name is there; the server never overwrites it: a person renames one.
