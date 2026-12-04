<!-- SPDX-License-Identifier: Apache-2.0 -->

# Operability checklist

Can this change be deployed, observed, diagnosed and rolled back by someone who did not write it? The
organisation's own deployment conventions, when a knowledge base or `AGENTS.md` states them, come first.

## Logs

- Structured (key and value), at the right level: `error` for what needs a person, `warning` for what is
  degraded but handled, `info` for business events, `debug` for the rest.
- An error log carries the exception with its stack trace and the identifiers needed to find the case
  (request, user or tenant id, the object's id), not the payload.
- No secrets, tokens, passwords, personal data or full request bodies in logs.
- No log line per item in a large loop; no log that fires on every health check.
- An exception is either handled or logged and re-raised, not logged at every layer it passes through.

## Errors and signals

- Errors reach the error tracker or the metrics the team watches; a swallowed exception is invisible.
- A new background job, consumer or scheduled task: how does anyone know it stopped running or keeps failing?
- Metrics added have bounded label values (never a user id, a URL with ids, a free text).
- A health or readiness check reflects whether the service can serve; it does not call every dependency on
  each probe, and a liveness check never fails because a dependency is down.

## Configuration

- A new setting has a safe default, is documented, and is validated at start-up (fail fast on a malformed
  value rather than at the first request).
- Secrets come from the secret store, never a default value in code or a committed file.
- Environment-specific values (URLs, sizes, feature switches) are configuration, not constants.
- A feature flag has a name, a default (off for a risky change) and an owner; the code under the flag and the
  code without it both work.

## Deployment

- Rolling deployment: old and new versions run side by side for a while. Do they share a schema, a queue, a
  cache format, a file format, and do both understand it?
- Migrations run once, before the new version serves, not at every replica's start.
- Ordering with other services: does this change need another one deployed first?
- Container image: a pinned base image, a non-root user, no build tools or secrets in the final layer, a
  `.dockerignore` that keeps `.git` and local files out.
- Deployment manifests or charts: resource requests and limits, probes, a disruption budget for several
  replicas, no `latest` tag, no privilege added.
- Graceful shutdown: the process stops taking work on its termination signal and finishes or hands back
  what it has in flight.

## Rollback

- Can the previous version run against the state this version leaves (schema, data, messages in the queue)?
  If not, the review says so and asks for a plan.
- A one-way change (a data deletion, an external call that cannot be undone, a message sent to customers)
  ships behind a flag or with explicit sign-off.

## Documentation

Behaviour a user or an operator sees changed: the user documentation, the runbook, the changelog and the
configuration reference move in the same change.
