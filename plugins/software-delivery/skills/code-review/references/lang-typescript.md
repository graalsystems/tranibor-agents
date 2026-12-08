<!-- SPDX-License-Identifier: Apache-2.0 -->

# TypeScript and JavaScript pitfalls

The traps a TypeScript diff falls into most often. Check that the compiler (`tsc` with `strict`) and the
linter ran on the change; many of these have a lint rule (`@typescript-eslint/no-floating-promises`,
`no-explicit-any`, `react-hooks/exhaustive-deps`).

## Types that lie

| Pitfall | Why it bites | Instead |
|:--|:--|:--|
| `any`, `as SomeType`, the non-null `!` | the compiler stops checking exactly where the value is uncertain | `unknown` and narrowing; a type guard; handle the `undefined` case |
| `JSON.parse`, `response.json()`, `localStorage` read as a typed value | they return whatever the other side sent | validate at the boundary (a schema library such as zod), then use the inferred type |
| `@ts-ignore` | silences any error, now and later | `@ts-expect-error` with a reason, which fails once the error is gone |
| a `switch` on a union without an exhaustive default | a new member falls through silently | a `default` that assigns the value to `never` |
| `catch (e)` used as `Error` | anything can be thrown | `catch (e: unknown)` and narrow with `instanceof Error` |
| optional chaining everywhere (`a?.b?.c`) | a value that must exist is silently `undefined` further on | fail where the invariant is broken |

## Values and operators

- `==` coerces (`0 == ""`, `null == undefined`): use `===`.
- `||` replaces `0`, `""` and `false` with the default; `??` only replaces `null` and `undefined`.
- `array.sort()` without a comparator sorts as strings (`[10, 9, 1]` becomes `[1, 10, 9]`) and sorts in place;
  `toSorted` returns a copy.
- Numbers above `Number.MAX_SAFE_INTEGER` (2^53 - 1) lose precision: a 64-bit id from an API must stay a string.
- `Date`: months start at 0; `new Date("2026-03-01")` is UTC while `new Date(2026, 2, 1)` is local time;
  formatting without an explicit time zone depends on the machine.
- A regular expression with the `g` flag keeps `lastIndex` between `test` calls.
- Floating point for money: integer minor units or a decimal library.

## Promises and async

| Pitfall | Symptom | Instead |
|:--|:--|:--|
| a promise neither awaited nor caught (floating) | errors become unhandled rejections; work runs after the caller thinks it is done | `await` it, or `void` it explicitly with a `.catch` |
| `array.forEach(async ...)` | nothing waits for the callbacks | `for … of` with `await`, or `await Promise.all(array.map(...))` |
| `Promise.all` over independent calls that may fail | the first failure rejects; the others keep running unobserved | `Promise.allSettled` when partial success is acceptable |
| `await` inside a loop over independent items | runs them one after another | `Promise.all` with a concurrency limit |
| `fetch` without a timeout or abort signal | hangs as long as the server does | `AbortSignal.timeout(ms)` |
| `fetch` result used without checking `response.ok` | a 404 or 500 is treated as success | check the status before reading the body |

## Security in the browser and in Node

- Raw HTML from any user-controlled source (`innerHTML`, `dangerouslySetInnerHTML`, `v-html`,
  `insertAdjacentHTML`): cross-site scripting unless it is sanitised with a maintained sanitiser.
- A link or redirect built from input (`href`, `window.location`) accepts `javascript:` URLs unless the scheme
  is checked.
- Deep-merging an untrusted object (`Object.assign`, a recursive merge, a query-string parser) can set
  `__proto__`: prototype pollution. Use `Object.create(null)` or a `Map`, and reject those keys.
- Tokens in `localStorage` are readable by any script on the page; prefer an `HttpOnly` cookie.
- Anything in a client bundle is public: environment variables exposed to the browser (prefixed `VITE_`,
  `NEXT_PUBLIC_` and the like) must hold no secret.
- Node: `child_process.exec` with a string built from input; `path.join` with user input (resolve and check
  the prefix); `eval` and `new Function`.

## React

- Hooks: an effect's dependency list that omits a value it reads (stale closure) or includes an object
  created on every render (infinite loop); an effect that subscribes, fetches or sets a timer without a
  cleanup (a request that resolves after unmount, a leaked listener).
- State mutated in place (`state.items.push(x)`) instead of replaced: no re-render, or a wrong one.
- A list rendered with the array index as `key` when items can be inserted, removed or reordered.
- Data fetched in many components without a shared cache; loading and error states not handled.
- Accessibility: a clickable `div` instead of a `button`, an input without a label, an image without `alt`.

## Modules and build

- A dependency imported in full for one function; a server-only module imported into client code.
- Mixed ESM and CommonJS imports that work in tests but not in the build, or the reverse.
- A change to `tsconfig` or the lint configuration that loosens checks for the whole project.
