---
id: connector.mcp.documents-sharepoint
title: Connect SharePoint and OneDrive documents, as each person
applies_to: {connector: mcp/documents-sharepoint}
audience: org_admin
version: 1
reviewed: 2026-12-12
vendor_docs:
  - {title: "Register an application in Microsoft Entra ID", url: "https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app"}
  - {title: "Add and manage application credentials", url: "https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials"}
  - {title: "Grant tenant-wide admin consent to an application", url: "https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent"}
  - {title: "Microsoft Graph permissions reference", url: "https://learn.microsoft.com/en-us/graph/permissions-reference"}
  - {title: "Use the Microsoft Search API to search OneDrive and SharePoint content", url: "https://learn.microsoft.com/en-us/graph/search-concept-files"}
  - {title: "Search query API (searchRequest)", url: "https://learn.microsoft.com/en-us/graph/api/search-query"}
  - {title: "Keyword Query Language (KQL) syntax reference", url: "https://learn.microsoft.com/en-us/sharepoint/dev/general-development/keyword-query-language-kql-syntax-reference"}
  - {title: "Search for sites (site: list)", url: "https://learn.microsoft.com/en-us/graph/api/site-search"}
  - {title: "Download the contents of a driveItem (Graph's redirect to a pre-authenticated address)", url: "https://learn.microsoft.com/en-us/graph/api/driveitem-get-content"}
  - {title: "Working with Excel in Microsoft Graph (workbook API)", url: "https://learn.microsoft.com/en-us/graph/api/resources/excel"}
  - {title: "OAuth 2.0 authorization code flow", url: "https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow"}
  - {title: "user: revokeSignInSessions", url: "https://learn.microsoft.com/en-us/graph/api/user-revokesigninsessions"}
egress: ["graph.microsoft.com", "login.microsoftonline.com", "<tenant>.sharepoint.com and <tenant>-my.sharepoint.com, to read Word, PowerPoint, PDF and text files"]
values: ["api_url", "public_url", "org"]
fields:
  graph_url: "always https://graph.microsoft.com (required): the one Graph address, a field because the platform opens the network from fields"
  sharepoint_url: "optional, https://<tenant>.sharepoint.com: where Graph serves the content of a SharePoint file from; set it, with onedrive_url, to read Word, PowerPoint, PDF and text files"
  onedrive_url: "optional, https://<tenant>-my.sharepoint.com: where Graph serves the content of a OneDrive file from; set it with sharepoint_url"
  identity_modes: "[user_consent]: each person connects their own account; the server has no identity of its own"
  user_consent: "the tenant's authorize and token endpoints, the application's client id, the client secret's reference, and the three scopes: offline_access, Files.Read.All, Sites.Read.All"
---

## Before you start

This is the **SharePoint provider** of the `documents` plugin: its server, `documents-sharepoint`, implements the
profile `documents/documents@1` for the documents of SharePoint and OneDrive. Install both plugins in your
organisation (Catalogue, **Plugins**): `documents` first, then `documents-sharepoint`, which requires it. The
server runs in the platform; there is nothing to host. A plugin that brings a server needs a second person's
approval. The `documents` plugin's page on the documentation site says what the profile promises and how to combine
this provider with another source.

You also need:

- A Microsoft Entra tenant where you can register an application, and someone who can grant tenant-wide admin
  consent (a Privileged Role Administrator, Cloud Application Administrator or Application Administrator).
  `Files.Read.All` and `Sites.Read.All` always need an administrator's consent.
- A platform administrator of this Tranibor deployment: the application's client secret is read from the
  deployment's environment (`env:`), which only they write.
- Read what this provider promises, and what it does not do, before you give anyone access:
  - **Live and permission-exact.** Every call is made with the signed-in person's own Microsoft token, so Microsoft's
    search returns only what that person may open in SharePoint and OneDrive, and a right withdrawn in Microsoft 365
    is gone at the next call. The server keeps no index, no copy, no cache and no log of what was searched.
  - **It searches every kind of file, and reads some of them.** A search finds Word, PDF, PowerPoint, text and other
    files too, with a snippet and the address to open them. `read_document` returns the text, as Markdown, of:
    Excel workbooks (`.xlsx`) always; and, once you have set the tenant's SharePoint and OneDrive addresses (step 2
    of "In Tranibor"), Word (`.docx`), PowerPoint (`.pptx`), PDF (**its text layer only: there is no OCR, a scan answers
    `no_text_layer`**), `.txt`, `.md`, `.csv` and `.html`. **It never reads** the legacy binary formats (`.doc`,
    `.xls`, `.ppt`), Open Document, RTF, images, archives, SharePoint pages, nor a file over 25 MiB: they answer
    `unsupported_format` or `too_large`, with the address to open them. Why two addresses: Microsoft Graph serves a
    file's content from a redirect to the tenant's own `*.sharepoint.com` host, and the platform opens this connector's
    network only to hosts it reads from its configuration. The server fetches that redirect without the person's
    token, from those two hosts only, for one hop, and keeps nothing.
- This procedure was written from Microsoft's documentation and the plugin's fake tenant; it has **not** been run
  against a real tenant (see the end of "Test it").

## At Microsoft Entra

1. **Register the application.** Entra admin center, Identity, Applications, App registrations, **New
   registration**: name `tranibor-documents-sharepoint`, supported account types **Accounts in this
   organizational directory only** (single tenant). Redirect URI: platform **Web**,
   `{{api_url}}/api/v1/me/connected-accounts/callback`. Register.
2. **Copy two ids** from its Overview: the Application (client) ID and the Directory (tenant) ID.
3. **Remove what Entra adds by default.** API permissions: remove `User.Read`. The server never reads a profile; the
   platform asks Graph for the scopes below only.
4. **Add three delegated permissions.** API permissions, **Add a permission**, Microsoft Graph, **Delegated
   permissions**: `offline_access`, `Files.Read.All` and `Sites.Read.All`. Never an application permission, never a
   `ReadWrite`, never `Sites.FullControl.All`: this provider cannot write, and the connector's schema refuses any
   other scope.
5. **Grant admin consent** for the tenant (**Grant admin consent for <tenant>**), so that each person is not asked
   to consent on their own. Every permission shows *Granted*.
6. **A client secret.** Certificates & secrets, **New client secret**, an expiry your policy allows (note the date:
   Tranibor cannot read Graph for anyone once it expires). Copy its **Value** once and hand it to the platform
   administrator through your secret manager, never by mail or chat.
7. **Authentication.** Leave implicit grant off (no access tokens, no ID tokens) and **Allow public client flows**
   off.

## Permissions

- Delegated only: Tranibor reads SharePoint and OneDrive as the person who asks, never with an identity of its own,
  so Microsoft decides what that person may read. A call without the person's connected account is refused before
  anything reaches Graph.
- `Files.Read.All` and `Sites.Read.All` are what Microsoft Graph's search of files needs together; they also cover
  reading a workbook and listing sites. They are **delegated**: they reach only what the signed-in person can already
  open, never the whole tenant. `offline_access` gives Tranibor a refresh token, sealed in the person's own space.
- The provider writes nothing: its four tools are reads (`get_provider`, `search_documents`, `read_document`,
  `list_containers`), none needs an approval and none has an undo.
- The server stores nothing. It returns at most 20 documents per search, snippets of at most 300 characters as plain
  text, and at most 60000 characters of a document's text per call.
- The client secret stays with the platform, which redeems each person's code and refreshes their token; the server
  never receives it.

## In Tranibor

1. **The client secret (platform administrator).** Put the secret's value in the API's environment as
   `CONNECTOR_DOCUMENTS_SHAREPOINT_CLIENT_SECRET` (from your secret manager, as for any `env:` reference of the
   deployment), and allow `login.microsoftonline.com` and `graph.microsoft.com` in the organisation's network
   bounds, **and your tenant's two hosts, `<tenant>.sharepoint.com` and `<tenant>-my.sharepoint.com`, if you set them
   in the next step** (the platform checks each host against the bounds when it is typed).
2. **Declare the consent on the connector.** The plugin's install created the connector `documents-sharepoint`. Set
   its configuration (Connectors, `documents-sharepoint`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/documents-sharepoint`
   with a `config` body) to:

   ```yaml
   graph_url: https://graph.microsoft.com        # required, always this value
   sharepoint_url: https://<tenant>.sharepoint.com      # optional, with the next one
   onedrive_url: https://<tenant>-my.sharepoint.com     # optional, with the previous one
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://login.microsoftonline.com/<tenant id>/oauth2/v2.0/authorize
     token_endpoint: https://login.microsoftonline.com/<tenant id>/oauth2/v2.0/token
     client_id: <client id>
     client_secret_ref: env:CONNECTOR_DOCUMENTS_SHAREPOINT_CLIENT_SECRET
     scopes: [offline_access, Files.Read.All, Sites.Read.All]
   ```

   The server's schema refuses another mode, a multi-tenant endpoint (`common`, `organizations`), a missing scope
   and any other scope. Microsoft offers no revocation endpoint for these tokens: leave none.

   **`sharepoint_url` and `onedrive_url`** are your tenant's own addresses: the name before `.sharepoint.com` in the
   address of any of your SharePoint sites (`https://contoso.sharepoint.com/sites/team` gives `contoso`), and the same
   name followed by `-my` for OneDrive. Set them both to let `read_document` read Word, PowerPoint, PDF and text
   files; leave them out and the connector reads Excel workbooks only, and a Word or PDF file answers
   `unsupported_format` with a message that names these two settings. They accept `https://<name>.sharepoint.com` and
   `https://<name>-my.sharepoint.com` only (no path, no port, no other domain): a tenant with a custom domain for its
   file links, or a sovereign cloud, is not served by this version. **`graph_url` is required**: a connector set up
   with version 0.1.0 of this plugin stays unconfigured after the upgrade until you add it.
3. **Bind it.** An assistant that needs documents binds its need to this connector with the `user_consent`
   identity (the installation's bindings), or names the profile `documents/documents@1` and lets every instance of
   it answer. Its tools are `<need>__search_documents`, `<need>__read_document`, `<need>__list_containers` and
   `<need>__get_provider`.
4. **Each person connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect** next to
   `documents-sharepoint`, then Microsoft's sign-in. Until they do, a tool answers `account_not_connected` with that
   page's address, and the assistant goes on without the source.

## Test it

Use two people whose rights differ: Alex has a file on a SharePoint site that Camille may not open.

1. As Alex, ask an assistant bound to the connector to find a word that only that file holds: it calls
   `search_documents` and lists the file with its snippet, its site and its address.
2. As Camille, ask for the same word: the file is **not** in the answer, and asking to read it by the id Alex's search
   gave answers `not_found`. This is the check that matters: do it before anyone else relies on the connector.
3. Ask for the sites Camille sees (`list_containers`), then for the same word inside one of them (`container`).
4. Ask to read an Excel workbook found by a search: the text comes as Markdown tables, a sheet per heading, with a
   line in italics when rows or columns were left out. With the two addresses set, ask to read a Word document, a
   PowerPoint deck and a PDF of your own, and one that lives in somebody's OneDrive: the text comes as Markdown (a
   heading per slide or page). Ask to read a scanned PDF: the answer is `no_text_layer` with its address. Ask to read
   an old `.doc`: the answer is `unsupported_format`. Then remove `sharepoint_url` and `onedrive_url`: the Word
   document answers `unsupported_format` and names the settings.
5. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers `account_not_connected`
   and nothing reaches Microsoft.
**Not confirmed.** Everything above is from Microsoft's documentation and the plugin's fake; it has not run against a
real tenant. On the first one, check:

- that Graph's search returns `parentReference.siteId` and `file.mimeType` for every hit (the server tolerates their
  absence: the container is then empty and the type is guessed from the file's name);
- that a site is found by the id the search gives (`/sites/{id}`), including OneDrive personal sites;
- that the search's `path:"<site address>"` restriction narrows a search to one site as intended;
- that a workbook's `usedRange` and `range(address=...)` answer for every `.xlsx` the person may open (a workbook
  Microsoft cannot open, an encrypted or a very large one, answers an error the server reports as
  `upstream_error` or `invalid_arguments`);
- that `/content` answers a 302 to exactly `<tenant>.sharepoint.com` or `<tenant>-my.sharepoint.com`, on a library file
  and on a OneDrive file, and that the address downloads **without** an `Authorization` header (the server never sends
  one). A redirect to any other host answers `upstream_error` naming it: tell the plugin's maintainers which one;
- that the platform opens the network to the two hosts you set (a download that times out means it did not).

## When it fails

- **`account_not_connected`**: the person has not connected their account, or disconnected it, or the connector's
  consent settings changed since they connected (Tranibor then asks them to connect again).
- **`identity_unavailable`**: no person's token came with the call (the need is not bound `user_consent`), or
  Microsoft refused it: expired, revoked, or the client secret expired. Renew the secret, then each person connects
  again.
- **`forbidden`**: the tenant has not consented to `Files.Read.All` or `Sites.Read.All`, or a Conditional Access
  policy refuses the platform. Grant the consent again; check the sign-in logs of the application.
- **`not_found`** on a document the person was just told about: they may no longer see it, or it was deleted or
  moved. Microsoft does not say which, and neither does the server.
- **`unsupported_format`**: the file is a format this server does not read (a legacy `.doc`, `.xls`, `.ppt`, an image,
  an archive), is damaged or has a password, or is a Word, PowerPoint, PDF or text file on a connector whose
  `sharepoint_url` and `onedrive_url` are not set (the message says which). Open it at the `url` the search returned.
- **`no_text_layer`**: a PDF with no text to extract (a scan). This server does no OCR; open it at its `url`.
- **`upstream_error`** that says Graph redirected the download to a host that is not set: add that tenant host to
  `sharepoint_url` or `onedrive_url` if it is one of your tenant's, otherwise leave it refused.
- **`too_large`**: the file is over 25 MiB, or converts to more than the server holds. Open it at its `url`.
- **AADSTS50011** at sign-in: the redirect URI is not exactly `{{api_url}}/api/v1/me/connected-accounts/callback`.
- **AADSTS65001** at sign-in: admin consent was not granted, or a scope asked is not on the application.
- **`rate_limited`**: Microsoft throttled the calls; the message says when to retry.
- **To cut every access of a person at once**, beyond disconnecting their account: revoke their sessions in Entra
  (`revokeSignInSessions`), which invalidates the refresh token Tranibor holds.
