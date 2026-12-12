# RSSPhaser v2 threat model

Status: updated at the end of M3 (the design requires it before M3,
[design section 6](../V2_DESIGN.md#6-security-and-privacy)). The table below is design intent
with the milestone that builds each mitigation. The [M3 controls](#m3-controls-built-and-tested)
section lists what M3 delivered and the tests that show it, and
[Remaining risks](#remaining-risks) lists what is still open. Mitigations of later milestones
(M5, M6) are not built yet. Not legal advice. See also the
[privacy data map](privacy-data-map.md).

Words in short: SSRF is Server-Side Request Forgery, IDOR is Insecure Direct Object Reference,
TOTP is a time-based one-time password (authenticator app codes), IP is Internet Protocol.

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
| Spam relay through digests | Review-first default; quotas (contacts and digests per workspace, recipients per digest, emails per day); per-workspace and global pause switches; collections checked as owned when saving, when a run is frozen and before queuing; one email per recipient per run and no repeat of an article; send-rate limit (`digest_emails_per_minute`); only owners and admins reach digests, others get 404; test sends only to the requester and limited to 10 an hour; From is always the instance address; audit entries; unsubscribe link and one-click headers; rows stuck mid-send are held for a person, never re-sent | 3.10 | M6 (quotas and audit log basis in M3) |
| Insecure Direct Object Reference (IDOR) | All queries go through `workspace_role_or_404` and `collection_role_or_404`; tests prove "not found" on other workspaces' objects; administrators do not browse workspace content; no "log in as another user" | 3.7 | M2 onward, with each feature |
| Cross-site scripting through feed content | Only http/https links rendered; `rel="noopener noreferrer"`; upstream HTML sanitized at ingest with `nh3`; auto-escaping templates; Content Security Policy; sandboxed preview frames with scripts disabled; PNG/JPEG logos only | 3.7, 3.10, 6 | M1 (strict Content Security Policy, auto-escaping templates), M2 (ingest), M6 (digest previews, logos) |
| Token leakage (feed tokens, reset links, secrets) | Feed tokens hashed at rest; feed tokens and account keys redacted from logs, `Referrer-Policy: no-referrer`, several revocable links per user; source query strings masked in admin; secrets from env or `*_FILE`; start-up refused with example secrets | 3.7, 3.8 | M1 (secrets from `*_FILE`, example secrets refused at start-up), M2 (feeds), M3 (logging, hardening) |
| Brute force against sign-in | allauth rate limits (on `/accounts/login/` and, because `/admin/login/` redirects to it, on the admin sign-in) with counters in the shared database cache; second factor mandatory for administrators; session list and sign-out of other sessions; 12-hour sessions | 3.1, 3.7 | M1 (allauth's default sign-in limits on `/accounts/login/` and `/admin/login/`, 12-hour sessions), M3 (second factor, session list) |
| Supply chain (dependencies, image) | Hash-locked requirements ([ADR 0006](../adr/0006-lock-with-uv-install-with-pip.md)); Dependabot; pip-audit and image scan in CI; SBOM per release; image base pinned by digest; hardened container | 3.1, 9 | M1 (lock, audit), M3 (hardening) |

## M3 controls built and tested

Test names are in the files named; they run in the project's test suite (SQLite, MariaDB and
PostgreSQL). "Done" means the control exists in code and the named test covers it; it does not
mean the control was tried on a production instance.

| Threat | Control (done in M3) | Tests |
|---|---|---|
| Brute force against sign-in | Failed sign-ins limited per address and per login name (allauth); expensive actions limited per caller; administrators need a second factor in every session; session list with sign-out of other sessions | `core/tests/test_throttle.py`: `test_failed_sign_ins_limited`, `test_preview_throttled_after_limit`; `accounts/tests/test_second_factor.py`: `test_staff_without_totp_cannot_reach_admin_or_pages`, `test_password_only_session_must_enter_a_code_once_the_app_exists`, `test_unproven_session_cannot_reach_recovery_codes_with_the_password` |
| Account takeover by a stolen or reset second factor | Recovery codes end when the app is reset; authenticator secrets never shown in the admin; every removal audit-logged | `test_second_factor.py`: `test_admin_never_shows_a_second_factor_secret`, `test_admin_reset_ends_the_old_recovery_codes`, `test_admin_deleting_an_authenticator_is_recorded` |
| Forged client address (audit and throttles) | Right-most `X-Forwarded-For` entry when `TRUST_PROXY_HEADERS` is on, else the connection address | `core/tests/test_audit.py`: `test_client_ip_ignores_forged_forwarded_entries`, `test_client_ip_falls_back_when_the_forwarded_entry_is_not_an_address` |
| Forged Host header in emailed links | Every emailed link is built from `PUBLIC_BASE_URL` | `accounts/tests/test_invitations.py`: `test_invitation_and_reset_mails_carry_no_forged_domain`, `test_email_confirmation_mail_carries_no_forged_domain` |
| Reused or old invitation link | Links work once and expire after 3 days | `test_invitations.py`: `test_invitation_link_single_use_and_expiry`, `test_expired_invitation_link_is_refused` |
| Spam and resource abuse | Quotas on subscriptions, wordlists, terms and feed links; bulk actions stop at the limit | `core/tests/test_quotas.py` (all), for example `test_check_room_limits_and_zero_means_unlimited` |
| Untraceable actions | Audit log of security-relevant actions, read-only in the admin, pruned by age, kept after the user is deleted | `test_audit.py`: `test_audit_admin_is_read_only`, `test_entry_survives_user_deletion`, `test_prune_audit_and_events`, `test_instance_settings_change_records_field_names_only` |
| Secrets in logs | Feed tokens, password-reset and invitation keys and email-confirmation keys hidden in application and gunicorn access logs (the reverse proxy's own log is the operator's to protect); failed sign-ins for unknown names store no target | `core/tests/test_logging.py`: `test_formatters_redact_feed_token_in_message`, `test_formatters_redact_reset_keys_in_message`; `test_gunicorn_logging.py`: `test_access_log_atoms_redact_the_token`, `test_access_log_atoms_redact_reset_and_confirmation_keys`; `test_audit.py`: `test_failed_sign_in_for_an_unknown_login_stores_no_target` |
| Probing for `/metrics` | Exists only with `METRICS_TOKEN`; every other request gets the ordinary 404, for every method | `core/tests/test_metrics.py`: `test_metrics_hidden_without_valid_token`, `test_metrics_unsafe_methods_without_token_look_like_an_unknown_page` |
| Silent failure of polling, sources or backups | Health page and email alerts (one on raise, a daily reminder, one on resolve) | `core/tests/test_alerts.py`: `test_alert_sent_once_reminded_daily_and_resolved`, `test_polling_stalled_detected`, `test_backup_failure_alert`, `test_backup_that_never_ran_alerts`; `test_instance_health.py` |
| Data loss | Daily database dump, 14 kept, failure recorded, dumps readable by the owner only | `core/tests/test_backup_script.py`: `test_success_keeps_the_newest_fourteen_and_writes_last_success`, `test_failure_leaves_no_new_dump_or_partial_and_writes_last_failure` |
| Compromised container | Read-only file system, no new privileges, no capabilities, process and memory limits, images pinned by digest, bootstrap variables hidden from `web` and `scheduler` | `core/tests/test_compose_hardening.py` (all) |
| Over-wide administrator view | No admin pages for workspace content; no "sign in as"; authenticator data hidden | `test_audit.py`: `test_audit_admin_is_read_only`; `test_second_factor.py`: `test_admin_never_shows_a_second_factor_secret` |
| Data export abuse | The export needs sign-in, is throttled, never holds secrets, is never cached | `accounts/tests/test_export.py`: `test_export_needs_sign_in_and_is_throttled`, `test_export_never_contains_secrets`, `test_download_is_never_cached` |

## M6 spam relay controls

What stops RSSPhaser being used to send mail to people who did not ask for it. Each row was read
from the code named; none was tried against a real mail provider.

| Control | Where | What it does |
|---|---|---|
| Two switches, off by default | `digests/permissions.py`, `digests/jobs.py` | `collections_enabled` and `digests_enabled` must both be on. While off, digest and contact pages answer 404 and the mail jobs do nothing |
| Owners and admins only | `digests/permissions.py` | Members and strangers get 404, never 403 |
| Review first | `Digest.mode` default `review`; `digests/due.py` | A scheduled digest makes a draft and waits for a person. Automatic mode is a choice per digest |
| Quotas | `core/quotas.py` | Contacts (500) and digests (20) per workspace, recipients per digest (50), emails per workspace per UTC day (500); 0 means unlimited. An approval over the daily limit is refused, or an automatic draft stays a draft |
| Pause switches | `InstanceSettings.digest_sending_paused`, `Workspace.digests_paused` | Global and per workspace. Queued rows wait and nothing is lost |
| Send rate | `digests/outbox.py` | At most `digest_emails_per_minute` (60) start sending in any rolling minute |
| One email per recipient per run, no double queue | `OutboundEmail` unique constraint; conditional updates in `digests/runs.py` | A double click or a second scheduler never queues or sends twice. A digest never sends the same saved article twice |
| Only the workspace's own collections | `digests/services.py`, `digests/runs.py` | Checked when the digest is saved, when a run is frozen and before queuing |
| Held, not repeated | `digests/outbox.py` | A row stuck sending for 15 minutes becomes needs review and is never re-sent automatically; retries stop after 4 attempts |
| Test sends | `core/throttle.py` (`DIGEST_TEST`) | Only to the person who asks, 10 an hour. Never through the outbox |
| Unsubscribe | `digests/unsubscribe.py`, `views_public.py` | A signed link, `List-Unsubscribe` and one-click headers. An unsubscribed recipient is never mailed again. Only invalid tokens count against the public page's limit (30 in 10 minutes), so valid unsubscribes are never blocked |
| Fixed sender | `digests/message.py` | From is the instance address, so a user cannot send as another domain. Reply-To is an owner or admin of the workspace |
| Content | `digests/message.py` | Only title, link, source, date, the client note and (when chosen) a plain-text summary. Internal comments and upstream HTML never go out; links must be http or https; no tracking |
| Audit | `core/audit.py` | Approve, skip, send now, test send, and deleting a digest or contact are recorded by number, never by name or address |

Known limits: a workspace owner chooses the recipients, so RSSPhaser cannot tell whether they
agreed to be mailed; the unsubscribe link and the quotas are the controls. There is no bounce
handling in v2.2.0, so an address that bounces keeps being mailed. A person who has been
unsubscribed by mistake cannot subscribe again in v2.2.0. SPF, DKIM and DMARC are the
operator's to set up (see the [administrator guide](../ADMIN_GUIDE.md#the-mailer-and-the-sender))
and were not verified with a real provider.

## M7 controls: collection feed links and the NVD key

Each row was read from the code named; none was tried against a live NVD.

| Threat | Control | Where |
|---|---|---|
| A collection feed address leaks (a shared screen, a chat, a log) and a stranger reads the collection | The token is random, shown once and stored only as a hash; it is hidden in logs like inbox tokens and the response carries `Referrer-Policy: no-referrer` and `Cache-Control: private`; a link is revoked in one click; unknown, revoked and out-of-scope links all answer the same 404 | `feeds/services.py` (`resolve`, `revoke`), `feeds/views.py` |
| A feed shows more than the owner meant | Only title, link, source label, date and client note: never comments or upstream HTML; at most 200 items; only the collection's owners create links | `feeds/builder.py`, `library/views_feeds.py` |
| A link outlives the right to share | `resolve` checks on every request that collections are on, the creator is active, still a member and still an owner or admin; a hand-over or delete revokes the collection's links; deactivating the creator revokes them | `feeds/services.py` |
| Link flooding | 20 active feed links per user (quota); creation and revocation are audited by number (`feed_link:<id>`), never the label or collection name | `feeds/services.py`, `core/quotas.py` |
| The NVD API key (a secret) leaks | Read with `env.secret` (or `NVD_API_KEY_FILE`); sent only in the `apiKey` header to `services.nvd.nist.gov` through the safe client; dropped on a redirect to another origin; never put in an error message, `last_error`, a log line or a page | `settings.py`, `sources/adapters/nvd.py`, `sources/http.py` |

Known limit: anyone who holds a collection feed address reads the collection's titles, links and
client notes; the control is revocation, not a second check.

## Remaining risks

- **Second-factor enrolment is first come, first served.** Whoever holds a password before the
  account has a second factor can enrol one. Mitigation is procedural: set it up at the first
  sign-in (operator and administrator guides). The invitation email does not say so.
- **Alerts run inside the scheduler.** A dead scheduler cannot send the "polling stalled" email.
  An outside check is needed (operator guide).
- **Trusting the proxy header.** One rule picks the client address for the audit log, the throttles
  and the sign-in library (allauth's rate limits and session list, through
  `AccountAdapter.get_client_ip`). With `TRUST_PROXY_HEADERS` on and no proxy in front, a client
  can choose the address that the audit log records; with it off behind a proxy, every entry shows the
  proxy's address. The operator must set it to match the deployment.
- **Operator and backups are fully trusted.** Dumps are compressed, not encrypted, and hold
  every user's data. A deletion in the site does not remove a person from older backups.
  That includes the second factor: the sign-in library's `MFAAdapter.encrypt` does nothing by
  default and RSSPhaser does not replace it (`MFA_ADAPTER` is not set), so authenticator-app
  secrets and the recovery-code seed sit in the database in the clear, and so in every dump. A
  leaked backup can therefore defeat the second factor (together with the password). Encrypting
  them with a key kept apart from `SECRET_KEY` (so that rotating `SECRET_KEY` does not break
  every authenticator) is on the roadmap, not done. Until then, protect backups like the
  database.
- **Outbound fetching limits.** No outbound HTTP proxy in v2.0; DNS lookups are outside the
  60-second fetch deadline; host-specific NAT64 prefixes are not detected by the private-address
  check, so such a network could let the scheduler reach an internal IPv4 address.
- **`/metrics` uses one static bearer token.** Serve the site over HTTPS only, and restrict
  `/metrics` to the monitoring host in the proxy.
- **Not verified.** Image digests against the registry; SPF, DKIM and DMARC with a real provider;
  the nginx example against a real certificate and site; every Docker command in the guides.
- **Events** are deleted after 30 days whether processed or not, as no consumer exists in v2.0.

## Open items

- OPML import: `defusedxml` is still the right choice to confirm at build (section 6).
- Setting names for allauth email-change confirmation to confirm at build (3.7).
- The digest spam controls are listed under "M6 spam relay controls". This model has not yet been
  re-read for the other M5 and M6 mitigations (add-by-link, digest previews, logos). Rate-limit
  numbers, quota values and audit retention were decided in M3 (see the
  [administrator guide](../ADMIN_GUIDE.md)).
- Third-party adapters run with full trust; the review process for them is undecided.
- Staging holds production data; its access controls and dump handling follow section 8 and need a runbook.
- Review this model again before the v2.0.0 go/no-go.
