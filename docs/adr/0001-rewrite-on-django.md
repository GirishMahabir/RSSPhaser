# 0001. Rewrite on Django

- Status: Accepted (2026-12-06)
- Records: [V2_DESIGN section 2](../V2_DESIGN.md#2-approach)

## Context

v1 is a single-user Flask app. v2 needs accounts, a second factor, email, and an
administration interface, for around 10 users. Contributors should not need a
JavaScript build chain.

## Decision

Rewrite on Django in the same repository. Production moves through an import tool, and
v1 stays runnable as the rollback path. Rejected alternatives:

- Evolve the Flask app: less migration work, but more hand-written account, email and
  administration code over time.
- API plus a separate JavaScript front end: largest rewrite, and a JavaScript build
  chain raises the bar for contributors.

## Consequences

- Accounts, admin and forms come from Django and django-allauth instead of our own code.
- v1 and v2 live side by side until v2.0.0 (design section 15, ruling 2).
- The interface is server-rendered; no front-end build step.
- Data must be migrated with `import_v1` (design section 8).
