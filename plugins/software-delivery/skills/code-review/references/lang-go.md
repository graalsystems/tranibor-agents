<!-- SPDX-License-Identifier: Apache-2.0 -->

# Go pitfalls

The traps a Go diff falls into most often. Check that `go vet`, the project's linter (`staticcheck`,
`golangci-lint`) and `go test -race` ran on the change: the race detector finds what reading rarely does.

## Errors

| Pitfall | Why it bites | Instead |
|:--|:--|:--|
| an error ignored (`_ = f()`, or a call whose error return is dropped) | the next line runs on a zero value | handle or return it; ignore only with a comment saying why |
| `err` shadowed with `:=` in an inner scope | the outer `err` stays `nil` and is returned as success | `=` for the outer variable; keep scopes short |
| wrapping with `%v` | callers can no longer match it | `fmt.Errorf("…: %w", err)`, then `errors.Is` / `errors.As` |
| comparing errors with `==` or by message | breaks as soon as the error is wrapped | `errors.Is`, `errors.As` |
| a typed nil pointer returned as an `error` interface | `err != nil` is true although the pointer is nil | return a literal `nil` on success |
| `panic` across a package boundary for an expected failure | crashes the caller's process | return an error; recover only at the top of a goroutine or handler |

## Goroutines and channels

- **Leaks**: a goroutine blocked forever on a send nobody receives, or a receive nobody sends; started
  without a way to stop it (no `context`, no done channel). Every goroutine needs an owner that waits for it.
- `sync.WaitGroup.Add` called inside the goroutine instead of before `go`: `Wait` can return early.
- Closing a channel from the receiver side, or closing it twice: panics. The sender closes.
- A `select` with an empty `default` in a loop is a busy loop.
- An unbuffered channel used where the sender must not block, or a buffer size chosen to hide a deadlock.
- `errgroup.Group` (with `WithContext`) is usually clearer than a hand-made `WaitGroup` plus error channel.

## Shared state

- Maps are not safe for concurrent writes (a fatal error, not a panic you can recover): protect them with a
  mutex or use `sync.Map` where it fits.
- A struct containing a `sync.Mutex` copied by value (a value receiver, a range copy) copies the lock;
  `go vet` reports it (`copylocks`).
- Slices share their backing array: `append` to a sub-slice can overwrite the original's elements; a slice
  passed to a goroutine and modified by the caller is a race.

## Loops and closures

- Before Go 1.22 a `for` loop variable is shared across iterations, so goroutines and closures capturing it
  all see the last value. From 1.22 each iteration has its own variable, **if the module's `go.mod` says
  `go 1.22` or later**: check the `go` line before ruling it out.
- `defer` inside a loop runs at function exit, not at the end of each iteration: files and locks pile up.
  Move the body into a function.
- Before Go 1.23, `time.After` in a long-lived loop allocates a timer per iteration that is not freed until it
  fires; use a `time.Timer` you reset.

## Context

- `context.Context` is the first parameter, named `ctx`, and is passed down to every call that does I/O; it is
  not stored in a struct.
- A function that receives a context but calls the network with `context.Background()` cannot be cancelled.
- `cancel` from `WithTimeout` or `WithCancel` is always called (`defer cancel()`), or the context leaks.
- Context values carry request-scoped data (a request id), not optional parameters.

## HTTP and I/O

- `http.Client{}` and `http.Get` have **no timeout**: set `Timeout` on the client, or a deadline on the context.
- `resp.Body` is closed (after checking the error) and drained when the connection should be reused.
- A status code other than 2xx is not an error for `http.Client`: check `resp.StatusCode`.
- A server without `ReadHeaderTimeout` (and read and write timeouts) is exposed to slow clients.
- `io.ReadAll` on an unbounded body: wrap it in `http.MaxBytesReader` or `io.LimitReader`.
- `database/sql`: `rows.Close()` deferred, `rows.Err()` checked after the loop, queries with placeholders, and
  `*sql.DB` shared (it is a pool), not opened per request.

## Security

- `math/rand` for tokens or secrets: use `crypto/rand`.
- `text/template` to produce HTML does no escaping: use `html/template`.
- `filepath.Join(base, userValue)` cleans `..` but does not keep the result under `base`: check the prefix
  after `filepath.Clean`, or use `os.Root` (Go 1.24 and later).
- `exec.Command("sh", "-c", userString)`: pass arguments separately instead.
- `InsecureSkipVerify: true` in a `tls.Config` that ships.

## Types and numbers

- Integer conversions (`int64` to `int32`, signed to unsigned) truncate silently.
- A zero value that is valid by accident (an empty string accepted as an id, a zero `time.Time` stored as a
  date).
- An exported API changed in a library module without a new major version path.
- `init()` functions with side effects (network, global registration that tests cannot undo).
