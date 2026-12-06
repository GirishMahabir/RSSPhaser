# 0003. One active scheduler, enforced by a database lease

- Status: Accepted
- Records: [V2_DESIGN section 2](../V2_DESIGN.md#2-approach) (guiding rules) and [section 3.1](../V2_DESIGN.md#31-runtime-docker-compose)

## Context

Two schedulers polling at once would duplicate fetches and could send duplicate
emails. v1 guarantees exactly one scheduler. The design adds no new datastore (no
Redis).

## Decision

Exactly one scheduler is active at a time. v2 enforces this with a lease row in the
existing database (`core.SchedulerLease`: holder and expiry), instead of relying only
on deployment discipline.

## Consequences

- No extra infrastructure; MariaDB stays the only datastore.
- A second scheduler process can start but stays idle until the lease expires.
- The scheduler heartbeat appears on the instance health page (section 7).
- More than one fetch worker is a designed, unbuilt path (section 5).
