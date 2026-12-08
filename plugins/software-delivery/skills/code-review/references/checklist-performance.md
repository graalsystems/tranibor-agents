<!-- SPDX-License-Identifier: Apache-2.0 -->

# Performance checklist

Review performance where the data or traffic is large, not everywhere. A remark about performance names the
size that makes it matter ("with 50,000 rows per tenant this loads them all per request"); a
micro-optimisation without a measurement is a `suggestion` at most.

## Work per request

- **N+1**: a query, HTTP call or file read inside a loop over results. Look for a loop whose body touches a
  lazy relation, a repository, a client. Fix: one query with a join or an `IN`, eager loading, a batch call.
- **Unbounded reads**: loading a whole table, collection, bucket listing or file into memory to filter,
  count or take the first item. Fix: filter, count and limit in the query; stream.
- **Repeated work**: the same computation, query or parse done several times per request, or on every
  request when it could be done once (a compiled regular expression, a parsed configuration, a client object).
- **Quadratic loops**: membership tests on a list inside a loop (`if x in list` over a big list), nested loops
  over two large collections, string concatenation in a loop in languages where it copies. Fix: a set or a
  map, a join, a builder.
- **Serialisation**: converting large objects to JSON several times, or returning far more fields than the
  caller uses.

## Database

- A new filter, join or sort on a large table has an index that serves it; a composite index's column order
  matches the query. When in doubt, ask for the query plan (`EXPLAIN ANALYZE` on realistic data).
- A function applied to an indexed column (`lower(email) = …`, a cast) defeats the index unless an index on
  the expression exists.
- `OFFSET` pagination gets slower with the page number; keyset pagination does not.
- `COUNT(*)` on a large table for every page view is expensive; is the exact count needed?
- Long transactions hold locks and block vacuum; keep them short, never wait on the network inside one.
- Connection pools: a new client or engine per request exhausts connections.

## I/O and concurrency

- Every network call has a timeout. A call without one can hang a worker forever under a slow dependency.
- Retries have a bound, exponential backoff and jitter; retrying immediately in a loop amplifies an outage.
- Blocking calls inside asynchronous code (a synchronous HTTP client, a sleep, a synchronous driver, heavy
  CPU work) stall every other task on the event loop.
- Independent calls made one after another could run concurrently, with a limit on concurrency.
- A lock held across I/O serialises every request behind the slowest call.

## Memory

- A whole file, response body or result set read into memory when it could be streamed.
- A cache without a size limit or expiry grows until the process dies.
- Large objects captured in closures, listeners or global registries that are never released.

## Caching

- What invalidates the entry when the source changes, and what does a stale value cost?
- The cache key includes everything the value depends on: tenant, user, locale, permissions. A key without
  the tenant serves one tenant's data to another.
- A cache in process memory is per replica: invalidation must reach all of them, or the entry must expire.

## Front end

- A dependency that adds a large amount to the bundle for a small use; an import of a whole library for one function.
- Renders: state that changes on every keystroke re-rendering a large tree; a new object or function passed
  as a property on every render to a memoised child; long lists rendered in full instead of virtualised.
- Requests: one per item in a list; no debounce on search-as-you-type; the same data fetched by several
  components without a shared cache.
- Images without dimensions or in sizes far larger than displayed.

## Hot paths

Logging at info level inside a tight loop, building debug strings that are discarded, metrics with a label per
user or request id (unbounded cardinality), regular expressions with nested quantifiers on user input
(catastrophic backtracking).
