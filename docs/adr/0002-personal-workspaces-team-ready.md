# 0002. Personal workspaces that own data, ready for teams

- Status: Accepted (decided 2026-12-06)
- Records: [V2_DESIGN section 3.2](../V2_DESIGN.md#32-workspaces-and-ownership-decided-2026-12-06)

## Context

v2.0 serves individuals, but team use is expected later. Retrofitting ownership from
users to teams would need a data migration.

## Decision

Every user gets a personal `Workspace` at creation. Subscriptions, wordlists, inbox
items, collections, auto-save rules, contacts, digests, quotas and branding belong to
the workspace. The account, read and dismiss marks, feed links, second-factor devices
and sessions belong to the user. URLs carry the workspace (`/w/<slug>/...`). v2.0
offers personal workspaces only. Sources stay instance-wide, so one fetch serves every
subscribing workspace.

## Consequences

- Team workspaces can be switched on later with no data migration.
- Every query must be scoped to a workspace; the single authorization helpers
  (section 3.7) enforce it and tests check for cross-workspace access.
- The workspace switcher stays hidden while a user has only one workspace.
