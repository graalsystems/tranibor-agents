---
title: "Social networks: the social plugin and its providers"
sidebar_label: Social networks
description: "The social plugin: the social/social@1 profile, the contract any provider's server serves to publish for an organisation on a social network. The providers today: social-linkedin, social-bluesky, social-mastodon, social-x, social-instagram and social-youtube."
profile: social/social@1
provider_labels: "social-linkedin: LinkedIn; social-bluesky: Bluesky; social-mastodon: Mastodon; social-x: X; social-instagram: Instagram; social-youtube: YouTube"
---

# Social networks: the social plugin and its providers

`social` is a profile plugin (core ADR 0224): it declares what a server must serve to publish for an organisation on a
social network, whatever the network, and runs no server itself. A provider plugin brings a server that implements the
profile. The providers today are `social-linkedin`, on LinkedIn's Posts API, as each person with their own consent,
`social-bluesky`, on Bluesky, as each member with an app password of their own, `social-mastodon`, on one Mastodon
instance, as each member with an access token of their own, `social-x`, on X (formerly Twitter), as each person with
their own consent, `social-instagram`, on Instagram, as the professional account whose access token a member gives, and
`social-youtube`, on YouTube, on the channels of each person with their own consent.
Instagram takes images and reels only, through an operation of its provider: it has no post of a text alone, and its API
deletes nothing. YouTube takes videos only, through an operation of its provider too.

## What the social plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `social/social@1` | 5 reads (the authors a person may publish as, a post, its comments, its figures, the instance) and 1 governed write with its compensation (publish a post, delete it) |

Every publication waits for a person's approval, and nothing in the profile likes, follows, comments or sends a
message: engagement stays a person's gesture. The full contract, with the arguments, the errors, the idempotence key
and the compensation of every tool, is
[PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/social/profiles/PROFILE.md).

## Install

Install `social` and a provider plugin: `social-linkedin`, `social-bluesky`, `social-mastodon`, `social-x`,
`social-instagram` or `social-youtube`, whose setup pages follow this one.
Agents name the profile, never a network, so another network is one more provider without changing a workflow. Several instances (several
networks, or several organisations) are told apart by `get_provider`.
