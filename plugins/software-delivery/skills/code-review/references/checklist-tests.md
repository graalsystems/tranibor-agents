<!-- SPDX-License-Identifier: Apache-2.0 -->

# Tests checklist

The question is not "are there tests" but "would these tests fail if the code were wrong".

## Does each test prove something?

- **It fails without the change.** Imagine the change reverted, or a condition inverted, a boundary moved by
  one, a constant returned: does a test go red? If none would, the behaviour is not tested, whatever the
  coverage says. When you can run it, revert the production lines and run the test.
- **It asserts the outcome a caller sees**: the return value, the stored state, the emitted event, the HTTP
  status *and* body. A test whose only assertion is "no exception", "called once" or "status 200" proves little.
- **The assertion is specific**: an exact value, not `is not None`, `len(x) > 0` or a substring that would
  also match the wrong answer.
- **One behaviour per test**, named after it (`test_refund_over_the_paid_amount_is_refused`), so a failure
  says what broke.
- **No logic in the test**: no loop or `if` that could skip the assertion; no expected value computed with the
  same code under test.

## Coverage of the specification

- One test (at least) per acceptance criterion; name the criterion in the test's name or docstring.
- The failure paths are tested, not only the happy path: invalid input, the caller who must be refused, the
  dependency that times out, the duplicate request.
- Boundaries: empty, one, the maximum, one past it.
- A bug fix comes with the test that reproduced the bug and failed before the fix.
- A permission check comes with the test of the caller who is refused, not only the one who is allowed.

## Mocks and fakes

- Mock at the boundary of the system (network, clock, third-party service), not the code's own collaborators:
  a test that mocks the function it should exercise tests the mock.
- A mock's behaviour matches the real thing: same errors, same shapes. A fake that never fails hides every
  error path.
- Prefer a real database (a container, an in-memory engine of the same kind) for code whose correctness
  depends on SQL: constraints, transactions, `NULL` handling and locking do not exist in a mock.
- Interaction assertions (`assert_called_with`) only where the interaction *is* the behaviour (an e-mail
  sent, a payment requested).

## Determinism

- No wall clock: time is injected or frozen. No sleeps to wait for something: wait on a condition with a
  timeout, or drive the scheduler.
- No randomness without a seed; no dependence on dictionary, set or file-system order, or on test order.
- No network to the outside world; no shared state between tests (a database cleaned per test or per
  transaction, temporary directories, environment restored).
- A test that "sometimes fails" is a defect to fix, not to retry.

## What must not happen in a diff

- A test deleted, skipped, marked expected-to-fail, or its assertion loosened to get green, without a
  sentence saying why: `blocking` until explained.
- A snapshot updated wholesale: read the snapshot diff as code; it is the assertion.
- A coverage threshold lowered, a file excluded from coverage, a linter rule disabled for the new code.
- Real personal data, real secrets or production dumps in fixtures.

## The right level

| Behaviour | Level |
|:--|:--|
| a pure function, a parser, a calculation | unit test; property-based tests for parsers and invariants |
| a query, a repository, a migration | integration test against the real engine |
| an HTTP route: status, body, authentication, authorisation, validation | API test through the framework's test client |
| a workflow across services | a few end-to-end tests of the main paths, not every case |
| a contract with another team's service | a contract test or a schema check, both sides |

A suite that tests everything end to end is slow and flaky; one that tests only units misses the wiring.
Ask for the cheapest test that would catch the defect you are worried about.

## Readability of tests

Tests are read when they fail. Arrange, act, assert, in that order; test data built by small factories with
only the fields that matter to the case shown; helpers that hide setup, not assertions.
