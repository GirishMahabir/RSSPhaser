# 0005. No background job queue yet

- Status: Accepted
- Records: [V2_DESIGN section 5](../V2_DESIGN.md#5-scalability-and-performance)

## Context

The target is 10 users and 200 sources. A job queue adds infrastructure and failure
modes, and the design adds no new datastore.

## Decision

Do not build a job queue in v2.0. Bounded operations run directly with hard caps
(previews scan at most the newest 5,000 excerpts; add-by-link times out after 10
seconds), and email goes through the outbox. Job code is written as service functions.
The trigger to revisit is a measured need, not a forecast.

## Consequences

- Fewer moving parts to operate.
- Service functions can move to Django's Tasks framework later; `django-tasks-db`
  (ORM-based, still pre-1.0) is the candidate.
- Long-running work must stay within the caps above until then.
