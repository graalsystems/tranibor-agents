---
title: "Articles: the articles plugin and its providers"
sidebar_label: Articles
description: "The articles plugin: the articles/articles@1 profile, the contract any provider's server serves to publish an organisation's articles on a long-form platform. The provider today: articles-devto."
profile: articles/articles@1
provider_labels: "articles-devto: dev.to"
---

# Articles: the articles plugin and its providers

`articles` is a profile plugin (core ADR 0224): it declares what a server must serve to publish an organisation's
articles on a long-form platform, whatever the platform, and runs no server itself. A provider plugin brings a server
that implements the profile. The provider today is `articles-devto`, on the Forem API of dev.to.

## What the articles plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `articles/articles@1` | 4 reads (the account's articles, one article, its figures, the instance) and 3 governed writes (a draft, its publication, its withdrawal as compensation) |

Publishing takes two approvals: the draft, which a person reads as the platform renders it, then its publication. The
original stays on the organisation's site, named by `canonical_url`. Medium has no API to write, so it is no provider:
a person imports the article into Medium from its canonical address. The full contract is
[PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/articles/profiles/PROFILE.md).

## Install

Install `articles` and a provider plugin: `articles-devto`, whose setup page follows this one. Agents name the profile,
never a platform, so another platform is one more provider without changing a workflow. Several instances are told
apart by `get_provider`.
