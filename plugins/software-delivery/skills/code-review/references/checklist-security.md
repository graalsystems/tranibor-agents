<!-- SPDX-License-Identifier: Apache-2.0 -->

# Security checklist

For the security pass of a general review. A diff whose main purpose is authentication, authorisation,
cryptography or a dependency deserves a dedicated security review as well (the `security-review` skill,
when it is available): say so in the review.

A finding is *exploitable* only when you can state the input that triggers it and what the attacker gains.
That is `blocking`. A weakness without a path to exploit it today is `to fix`.

## Method

1. **Entry points**: list what the diff adds or changes that receives outside input: routes, message
   consumers, webhooks, jobs reading files or buckets, CLI arguments, form fields, uploaded files, headers,
   and text that reaches a model.
2. **Follow each input to its sinks**: a query, a shell, a file path, a URL fetched, a template, a log, a
   redirect, a deserialiser, a model with tools. At each sink: validated? encoded for *that* sink? authorised?
3. **Defaults**: what does the change grant when configuration is missing? The safe choice must be the default.
4. **Outputs**: what goes back to the caller and to the logs?

## Authentication

- Every new route or handler has the authentication dependency, middleware or annotation the others have.
  A route added to a router that is mounted without it is public.
- A token is verified fully: signature with a pinned algorithm (never `none`, never the algorithm the token
  announces), issuer, audience, expiry, not-before. Decoding is not verifying.
- Webhooks verify the sender's signature over the raw body, compare it in constant time, and reject an old
  timestamp (replay).
- Secrets and tokens are compared in constant time, never with `==`.
- Sessions: regenerated at login, invalidated at logout and password change; cookies `Secure`, `HttpOnly`,
  `SameSite`.

## Authorisation

- The check is on the server, on every request; hiding a button is not a check.
- An object fetched by id is checked against the caller: owner, tenant, organisation, project. This is the
  most common real defect (IDOR): look at every `get(id)`, `findById`, `WHERE id = ?` the diff adds.
- A list or search filters by the caller's scope **in the query**, not after loading everything.
- A bulk or batch operation checks each item, not only the first.
- A check that depends on another service fails **closed** when that service errors or times out.
- A role or permission added: who gets it by default, and can a user grant it to themselves?

## Injection

| Sink | Safe form | Look for |
|:--|:--|:--|
| SQL | parameters, the query builder | strings built with concatenation, f-strings, `format`, template literals; an `ORDER BY` or column name taken from input without an allowlist |
| shell | an argument list, no shell | `shell=True`, `exec` of a string, backticks, input in a command line |
| HTML | the framework's auto-escaping | raw HTML insertion (`innerHTML`, `dangerouslySetInnerHTML`, `v-html`, `|safe`, `mark_safe`) with any user-controlled part |
| file path | resolve then check it stays under the base | `..`, absolute paths, joining a user value to a base directory, archive extraction without checking member paths |
| URL fetched | allowlist of hosts, no redirects to private ranges | a user-supplied URL fetched by the server (SSRF: cloud metadata address, localhost, internal services) |
| redirect | relative paths or an allowlist | `?next=` or `?return_to=` followed as is (open redirect) |
| log | structured fields | user text concatenated into a log line (forged lines, terminal escapes) |
| headers | the framework's API | CR/LF from input in a header value |
| model with tools | untrusted text kept as data, tools scoped, writes approved | a document, e-mail, ticket or web page passed to a model that can act, with no limit on what it can do |

## Secrets

- No key, token, password or connection string in code, tests, fixtures, examples, configuration files or
  container images. A test secret that looks real gets copied; use an obviously fake value.
- Secrets come from the platform's secret store or the environment, never from a file committed to git.
- Secrets never in URLs (they end up in proxy and server logs), never in logs or error messages, never
  returned by an API.
- A secret that appeared in a commit is compromised even if a later commit removes it: it needs rotation.

## Personal and sensitive data

- Logs, errors, analytics and traces do not carry personal data or tokens in full.
- An API returns only the fields the caller needs: a serialiser that dumps the whole model leaks the fields
  added later (password hashes, internal notes).
- Identifiers exposed to users are not guessable when guessing them matters.
- Retention: data the change starts storing has a reason, an owner and a deletion path.

## Cryptography

- No home-made cryptography, no MD5 or SHA-1 for anything security-related, no ECB mode, no static IV.
- Passwords hashed with a password hashing function (argon2, scrypt, bcrypt), never a plain fast hash.
- Random values for tokens come from a cryptographic generator (`secrets`, `crypto.randomBytes`,
  `SecureRandom`, `crypto/rand`), not a general-purpose one.
- TLS verification is never disabled, even "for now".

## Deserialisation and dynamic code

- No native deserialisation of untrusted data (`pickle`, Java `ObjectInputStream`, YAML loaders that build
  objects); use JSON or a safe loader.
- No `eval`, `exec`, `Function()`, dynamic import or reflection driven by input.
- XML parsers have external entities and DTDs disabled (XXE).

## Dependencies

For every added or upgraded package:

- Is it needed, or does the standard library or an existing dependency already do it?
- Maintained (recent releases, more than one maintainer), widely used, with an acceptable licence?
- A known advisory for this version? The organisation's scanner output, when present, says.
- Pinned in the lockfile, and the lockfile updated in the same change. A typosquatted name (one letter off a
  popular package) is a red flag.
- A new build or install script, a new registry or index: say so explicitly.

## Infrastructure in the diff

- Containers run as a non-root user, read-only file system where possible, no added capabilities.
- Least privilege: a service account, IAM role or token scoped to what the code calls, not `*`.
- Nothing exposed publicly by default (a new ingress, a public bucket, an open security group).
- CI: a workflow that runs code from a fork with access to secrets; an action or image pinned to a mutable tag.

## Errors

- Stack traces, SQL errors and internal paths are not sent to the client.
- An exception swallowed around a security check makes the check fail open.
