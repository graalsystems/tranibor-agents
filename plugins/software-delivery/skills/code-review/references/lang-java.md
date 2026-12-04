<!-- SPDX-License-Identifier: Apache-2.0 -->

# Java pitfalls

The traps a Java diff falls into most often. Check that the build's static analysis (compiler warnings,
Error Prone, SpotBugs, Sonar rules, whichever the project uses) ran on the change.

## Language and core library

| Pitfall | Why it bites | Instead |
|:--|:--|:--|
| `==` on `String`, `Integer`, `Long` | compares references; boxed values between -128 and 127 are cached, so it works in tests and fails in production | `equals`, or `Objects.equals` for nullable values |
| `equals` overridden without `hashCode` (or the reverse) | objects vanish from `HashMap` and `HashSet` | both, from the same fields; or a `record` |
| a mutable object used as a map key, then mutated | the entry can no longer be found | immutable keys |
| `Optional.get()` without a check; `Optional` as a field or parameter | the same null problem, in a box | `orElse`, `orElseThrow`, `map`; `Optional` as a return type only |
| `new BigDecimal(0.1)`; `BigDecimal.equals` | keeps the double's error; `equals` compares scale (`2.0` is not `2.00`) | `BigDecimal.valueOf` or the string constructor; `compareTo` for value equality; an explicit `RoundingMode` |
| `java.util.Date`, `Calendar`, `SimpleDateFormat` | mutable; `SimpleDateFormat` is not thread-safe | `java.time` (`Instant`, `ZonedDateTime`, `DateTimeFormatter`) |
| removing from a collection inside a for-each | `ConcurrentModificationException` | `removeIf`, or an explicit iterator |
| string concatenation in a loop | quadratic copying | `StringBuilder`, `String.join`, a collector |
| `Arrays.asList` treated as a resizable list | `add` throws | `new ArrayList<>(...)`, or `List.of` for an immutable one |

## Exceptions and resources

- `catch (Exception e)` that logs and continues, or rethrows a new exception without the cause: the
  diagnosis is lost. Wrap with the cause (`new X("…", e)`).
- `InterruptedException` caught and ignored: restore the flag (`Thread.currentThread().interrupt()`) or
  propagate it, or the thread can no longer be stopped.
- Streams, readers, connections, statements and result sets closed in `try`-with-resources, not in a `finally`
  that can itself throw or that is forgotten on one path.
- A checked exception converted to a runtime one far from where it can be handled.

## Concurrency

- A `HashMap`, `ArrayList` or a non-thread-safe formatter shared by request threads: use a concurrent
  collection or confine it.
- Double-checked locking without `volatile`; `synchronized` on a different object than the one guarding the
  state; a lock held across I/O.
- `parallelStream()` runs on the shared common pool: blocking work there starves the whole application.
- `CompletableFuture` chains without an executor run on the common pool; exceptions not handled
  (`exceptionally`, `handle`) are lost.
- Virtual threads: blocking inside `synchronized` pins the carrier thread on Java 21 to 23; prefer
  `ReentrantLock` there. Do not pool virtual threads.

## Spring

- `@Transactional` on a `private` method, or called from another method of the same bean, is ignored (the
  call bypasses the proxy). Same for `@Async`, `@Cacheable`, `@Retryable`.
- A transaction that calls a remote service holds a connection and locks for the whole call.
- Field injection (`@Autowired` on a field) hides dependencies and makes tests harder: constructor injection.
- An endpoint returning an entity directly can leak fields and trigger lazy loading during serialisation;
  return a DTO.
- `spring.jpa.open-in-view` left on hides N+1 queries in the view layer.
- Security: a new endpoint not covered by the security filter chain's matchers; method security
  (`@PreAuthorize`) missing on a service called from a new place; CSRF disabled without a reason.

## JPA and Hibernate

- A lazy association read in a loop: N+1. Fix with a fetch join, an entity graph or a batch size; not with
  `FetchType.EAGER`, which loads it everywhere.
- JPQL or native queries built by concatenation: injection. Use parameters (`:name`).
- `equals` and `hashCode` on entities based on a generated id change when the entity is persisted.
- Bulk updates (`UPDATE … WHERE`) bypass the persistence context: loaded entities are stale afterwards.
- Schema changes go through the migration tool (Flyway, Liquibase), never `ddl-auto=update` in a deployment.

## Serialisation and parsing

- `ObjectInputStream` on untrusted data: remote code execution. Jackson polymorphic typing
  (`activateDefaultTyping`, `@JsonTypeInfo` with class names) on untrusted input: the same.
- XML parsers (`DocumentBuilderFactory`, `SAXParserFactory`, `XMLInputFactory`) with DTDs and external
  entities enabled: XXE. Disable them explicitly.
- Jackson ignoring unknown properties hides a renamed field; failing on them breaks forward compatibility:
  the choice must be deliberate.

## Logging

- Parameterised messages (`log.info("order {} paid", id)`), not concatenation in a hot path.
- No secrets or personal data in log messages or in `toString` of objects that get logged (records and Lombok
  `@Data` print every field).
