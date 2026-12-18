# Security policy

## Reporting a vulnerability

Write to **security@graal.systems**, or open a
[private security advisory](https://github.com/graalsystems/tranibor-agents/security/advisories/new) on
GitHub. Please do not open a public issue: we would rather fix before we publish.

Include the plugin and its version, what you observed, how to reproduce it, and the impact you
estimate. We acknowledge within 3 working days and give a first assessment within 10. A vulnerability
in the platform itself, rather than in a plugin, follows the core's
[policy](https://github.com/graalsystems/tranibor/blob/main/SECURITY.md).

## Supported versions

A published plugin version is immutable: a fix is a new `metadata.version`, and upgrading the plugin
is the fix. Only the latest version of each plugin receives security fixes.

## What we consider a vulnerability

- A server that serves a tool its `operations` do not declare, or writes where it declares a read.
- A write a customer or the public can see that does not carry `human_approval: true`.
- A secret leak from a server or a hosted agent: into a log, a tool result, an image or the repository.
- A published archive, image or index whose signature does not verify against the identity in
  [CONTRIBUTING.md](CONTRIBUTING.md#publishing), or whose content differs from this repository at the
  published commit.

## What we do not consider a vulnerability

- An agent giving a poor answer: that is what the evals and the platform's gates are for.
- A model following an injected instruction **without that granting it any power**: the platform's
  scopes, the declared operations and the approvals apply just the same.
- A server's fake mode, which is not meant for production.
