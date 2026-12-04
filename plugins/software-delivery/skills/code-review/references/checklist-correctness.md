<!-- SPDX-License-Identifier: Apache-2.0 -->

# Correctness checklist

Does the code do what the specification asks, for every input, including the ones nobody wrote down?

## Against the specification

- Walk each acceptance criterion: name the line that makes it hold and the test that proves it. A criterion
  you cannot trace to code is a `blocking` remark.
- Look for behaviour the specification does not ask for: a changed default, a new side effect, a log or
  notification that was not there.

## Inputs and boundaries

| Ask | Typical defect |
|:--|:--|
| empty, null, missing | an empty list treated as "all"; `None` reaching `.lower()`; a missing key raising instead of defaulting |
| zero, one, many, the maximum | off-by-one in a range or a slice; the last page dropped; a limit of 0 meaning unlimited |
| negative, very large | a negative quantity accepted; an integer overflow; a float losing precision on money |
| duplicates | the same item processed twice; a set where order mattered, a list where uniqueness mattered |
| text | case, surrounding whitespace, Unicode normalisation, an emoji splitting a byte-length truncation |
| time | time zones, daylight saving change, end of month, leap day, a timestamp in seconds read as milliseconds |

## Errors and partial failure

- Every call that can fail: what happens when it does? Is the error handled, propagated with its cause, or
  swallowed? A broad `catch` that logs and continues usually hides a defect.
- A sequence of writes (database, then queue, then e-mail): what state is left when step two fails? Is it
  one transaction, or compensated, or at least retried safely?
- Is an error reported to the caller in a form it can act on, without leaking internals?
- A resource opened (file, connection, lock, temporary directory): is it released on every path, errors
  included?

## Retries and idempotency

- Anything that can be retried (a job, a message consumer, an HTTP call from a client with retries, a
  workflow activity) must give the same result when run twice: look for a double charge, a double insert,
  a counter incremented twice, a second e-mail.
- A check-then-act on shared state (`if not exists: insert`) is a race; it needs a unique constraint, an
  upsert or a lock.
- A retry loop needs a bound, a backoff and a distinction between errors worth retrying (timeouts, 503) and
  errors that are not (400, a validation error).

## Concurrency

- State shared between threads, tasks, requests or replicas: who writes it, under which lock, and can two
  writers interleave? An in-memory cache or counter is per replica.
- Ordering: can two events arrive out of order, or the same event twice? Does the code assume otherwise?
- A lock held across I/O, or two locks taken in different orders, can deadlock.

## State and logic

- A status field: list the transitions the code allows; is an illegal one (closed back to draft) refused?
- Boolean logic: a negated condition, `and`/`or` inverted, a guard that returns too early or not at all.
- Copies and mutation: is an object shared by reference mutated by a callee that should not touch it?
- Caching: what invalidates the entry when the source changes? What does a stale read cost?
- Configuration: what happens when a new setting is absent, empty or malformed? The default must be the safe one.

## Contracts inside the code

- A changed function signature, return type, exception or default: every caller still correct?
- A renamed or removed field, flag, event or file path still read somewhere (templates, scripts, other services)?
- Feature flags: both branches still work, and the old one is not silently broken.
