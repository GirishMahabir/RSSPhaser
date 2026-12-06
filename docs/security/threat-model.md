# RSSPhaser v2 threat model (draft)

Status: draft written at M1; the design requires it before M3 ([design section 6](../V2_DESIGN.md#6-security-and-privacy)).
Mitigations below are design intent. A milestone shows when each is built (milestones
in [design section 10](../V2_DESIGN.md#10-delivery-milestones)); nothing here is
verified yet unless M1 delivered it. Not legal advice.

## Assets

| Asset | Why it matters | Design |
|---|---|---|
| Contact lists (names, email addresses, organizations) | Personal data of third parties, such as clients | 3.10, 6 |
| Feed tokens | A token grants read access to a user's inbox | 3.8 |
| Administrator accounts | Control instance settings, users and sources | 3.7 |
| Session cookies | Hold a signed-in user's access | 3.7 |

## Actors

- Anonymous internet visitor.
- Authenticated member, possibly hostile toward other workspaces.
- Publisher of an upstream feed (controls feed content and server responses).
- Recipient of a digest.
- Operator or administrator (trusted; third-party adapter packages are fully trusted, 3.6).

## Entry points

- Sign-in and password reset pages (sign-up is off).
- Workspace pages and forms, including add-by-link, previews and wordlists.
- Feed endpoints `/f/<token>/rss.xml` and the legacy `/feed.xml`.
- The scheduler fetching upstream sources and importing OPML.
- Email digests and unsubscribe links.
- `/admin/`, `/healthz`, `/readyz` and optional `/metrics`.
- Container image and dependencies.

## Threats and mitigations

| Threat | Mitigation | Design | Milestone (inferred from the design's milestone table in section 10) |
|---|---|---|---|
| Server-Side Request Forgery (SSRF) through source addresses or add-by-link | Shared HTTP client blocks private, loopback, link-local and cloud-metadata addresses, re-checks every redirect (max 5), 10 MB cap, timeouts; add-by-link times out after 10 seconds | 3.6, 5 | M2 (safe HTTP client; moved from M3 in design section 10, because M2's adapters fetch remote content); add-by-link M5 |
| Spam relay through digests | Review-first default; quotas (recipients per digest, digests per workspace, emails per day); per-workspace and global kill switch; collections checked as owned when saving and before each send; send-rate limit; audit entries; unsubscribe link and header | 3.10 | M6 (quotas and audit log basis in M3) |
| Insecure Direct Object Reference (IDOR) | All queries go through `workspace_role_or_404` and `collection_role_or_404`; tests prove "not found" on other workspaces' objects; administrators do not browse workspace content; no "log in as another user" | 3.7 | M2 onward, with each feature |
| Cross-site scripting through feed content | Only http/https links rendered; `rel="noopener noreferrer"`; upstream HTML sanitized at ingest with `nh3`; auto-escaping templates; Content Security Policy; sandboxed preview frames with scripts disabled; PNG/JPEG logos only | 3.7, 3.10, 6 | M1 (strict Content Security Policy, auto-escaping templates), M2 (ingest), M6 (digest previews, logos) |
| Token leakage (feed tokens, reset links, secrets) | Feed tokens hashed at rest, redacted from access logs, `Referrer-Policy: no-referrer`, several revocable links per user; source query strings masked in admin; secrets from env or `*_FILE`; start-up refused with example secrets | 3.7, 3.8 | M1 (secrets from `*_FILE`, example secrets refused at start-up), M2 (feeds), M3 (logging, hardening) |
| Brute force against sign-in | allauth rate limits (on `/accounts/login/` and, because `/admin/login/` redirects to it, on the admin sign-in) with counters in the shared database cache; second factor mandatory for administrators; session list and sign-out of other sessions; 12-hour sessions | 3.1, 3.7 | M1 (allauth's default sign-in limits on `/accounts/login/` and `/admin/login/`, 12-hour sessions), M3 (second factor, session list) |
| Supply chain (dependencies, image) | Hash-locked requirements ([ADR 0006](../adr/0006-lock-with-uv-install-with-pip.md)); Dependabot; pip-audit and image scan in CI; SBOM per release; image base pinned by digest; hardened container | 3.1, 9 | M1 (lock, audit), M3 (hardening) |

## Open items

- OPML import: `defusedxml` is still the right choice to confirm at build (section 6).
- Setting names for allauth email-change confirmation to confirm at build (3.7).
- Rate-limit numbers, quota values and retention for audit data are not yet decided.
- Third-party adapters run with full trust; the review process for them is undecided.
- Staging holds production data; its access controls and dump handling follow section 8 and need a runbook.
- Operator guide: reverse proxy, TLS, `CSRF_TRUSTED_ORIGINS` (sections 3.7, 7).
- Review this model again before M3 starts and before the v2.0.0 go/no-go.
