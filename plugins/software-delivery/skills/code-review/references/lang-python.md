<!-- SPDX-License-Identifier: Apache-2.0 -->

# Python pitfalls

The traps a Python diff falls into most often, and what to ask for instead. The repository's own linters
and type checker (ruff, mypy, pyright) catch some of them: check they ran on the change, then read for the
rest.

## Language

| Pitfall | Why it bites | Instead |
|:--|:--|:--|
| a mutable default argument (`def f(items=[])`) | the same list is shared by every call | `None` then create it inside; `field(default_factory=list)` in a dataclass |
| a closure in a loop (`lambda: i`) | every closure sees the last `i` | bind it: `lambda i=i: i`, or `functools.partial` |
| a bare `except:` or `except BaseException` | swallows `KeyboardInterrupt`, `SystemExit` and `asyncio.CancelledError`, so cancellation and shutdown break | catch the specific exception; re-raise what you do not handle |
| `except Exception: pass` or log-and-continue | the error vanishes and the next step runs on bad state | handle it, or let it propagate with `raise … from err` |
| `assert` used to validate input or permissions | removed when Python runs with `-O` | an explicit check that raises |
| `x == None`, `is` on literals | wrong for objects that define `__eq__`; `is` on strings and numbers depends on interning | `is None`; `==` for values |
| iterating a generator twice | the second pass is empty, silently | materialise it once (`list(...)`) when it is reused |
| modifying a list or dict while iterating it | skipped items or `RuntimeError` | iterate over a copy, or build a new collection |
| `float` for money, `Decimal(0.1)` | binary rounding; `Decimal(0.1)` keeps the float's error | `Decimal("0.1")`, or integer minor units |
| `__eq__` defined without `__hash__` | instances become unhashable (or hash inconsistently) | define both, or a frozen dataclass |
| `functools.lru_cache` on a method or on an `async def` | keeps `self` alive forever; caches the coroutine object, which can be awaited only once | a cache keyed outside the instance; an async-aware cache |

## Time and randomness

- `datetime.now()` and `datetime.utcnow()` return naive datetimes (`utcnow` is deprecated since 3.12):
  comparing naive and aware values raises, and naive values are ambiguous. Use `datetime.now(UTC)`.
- Durations measured with `time.time()` jump with the system clock; use `time.monotonic()`.
- Tokens, passwords and identifiers that must not be guessed come from `secrets`, not `random`.

## Files, paths and processes

- `os.path.join(base, user_value)` and `Path(base) / user_value` **discard `base`** when the user value is
  absolute. Resolve the result and check `resolved.is_relative_to(base.resolve())`.
- `tarfile.extractall` and `zipfile` trust member names (`../`, absolute paths, links). On 3.12 and later pass
  `filter="data"` to `extractall`; otherwise check every member.
- `subprocess` with `shell=True` or a command built as a string: use a list of arguments, `check=True`, and a
  `timeout`.
- Files opened without a `with` block, or without `encoding="utf-8"` (the default depends on the platform).
- `tempfile.mktemp` is racy; use `NamedTemporaryFile` or `mkstemp`.

## Serialisation

- `pickle`, `shelve`, `marshal` on anything that crossed a trust boundary: arbitrary code execution.
- YAML: `yaml.safe_load` only; a loader that builds Python objects is the same risk as `pickle`.
- `json.dumps(..., default=str)` hides a wrong type that should have failed.

## HTTP clients

- `requests` has **no default timeout**: a call without `timeout=` can hang forever. `httpx` defaults to five
  seconds, which may be too short or too long; state it.
- A client (`requests.Session`, `httpx.Client`) created per call loses connection reuse; create it once, close it.
- `verify=False` disables TLS verification: never in code that ships.

## asyncio

| Pitfall | Symptom | Instead |
|:--|:--|:--|
| a blocking call in `async def` (`requests`, `time.sleep`, a synchronous driver, heavy CPU) | every request on the loop stalls | an async client, `await asyncio.sleep`, `asyncio.to_thread` for blocking work |
| a coroutine called without `await` | it never runs (a "never awaited" warning at best) | `await` it, or schedule it as a task |
| `asyncio.create_task(...)` result not kept | the task can be garbage-collected mid-execution; its exception is lost | keep a reference (a set, a `TaskGroup`) and observe its result |
| `asyncio.gather` without handling failures | one failure raises while the others keep running unobserved | `asyncio.TaskGroup` (3.11 and later), or `return_exceptions=True` and check each result |
| catching `CancelledError` and not re-raising | cancellation and timeouts stop working | clean up, then `raise` |
| one `AsyncSession` or connection shared by concurrent tasks | interleaved queries, corrupted state | one session per task or request |
| no timeout around an await on the network | a hung dependency hangs the task | `asyncio.timeout(...)` (3.11 and later) or the client's own timeout |

## Typing

- `Any`, `cast(...)` and `# type: ignore` (above all without an error code) switch the checker off where the
  bug is likely to be: each one needs a reason.
- An `Optional` return used without a check; a `dict[str, Any]` passed around instead of a typed model.
- A public function without annotations in a strictly typed code base.

## Frameworks

- **FastAPI**: an `async def` endpoint that calls blocking code blocks the loop (a plain `def` runs in a
  thread pool); returning an ORM object without a `response_model` (or a schema) can leak fields added later;
  exceptions in `BackgroundTasks` are not seen by the client and often not by anyone; a dependency with
  `yield` is where cleanup belongs.
- **pydantic v2**: `model_dump` / `model_validate`, not the v1 `dict()` / `parse_obj`; validation that should
  reject (an extra field, a coerced type) may be silently accepted unless the model says `extra="forbid"` or
  `strict=True`; secrets typed as `SecretStr` so they do not print.
- **SQLAlchemy**: a lazy relationship read in a loop (N+1; in async code it raises instead); a session kept
  across requests; `expire_on_commit` surprises after commit; `text()` with formatted strings instead of
  bound parameters.
- **Django**: a queryset iterated in a template or loop without `select_related` / `prefetch_related`;
  `raw()` and `extra()` with formatted strings; `DEBUG` or a permissive `ALLOWED_HOSTS` reaching a deployment.

## Modules and packaging

- Work at import time (connecting to a database, reading a file, starting a thread) makes tests and tools that
  import the module do it too.
- A new dependency added to the code but not to the project's manifest and lockfile, or added as a main
  dependency when only tests use it.
