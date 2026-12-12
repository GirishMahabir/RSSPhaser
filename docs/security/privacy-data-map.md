# RSSPhaser v2 privacy data map

This lists what RSSPhaser v2 stores about people, where, for how long, who can see it, and how
it is exported or deleted. **It is not legal advice.** It describes the software, not your
legal duties as the operator of an instance; ask a lawyer about those.

Words in short: IP is Internet Protocol (the network address of a visitor); the audit log is the
list of security-relevant actions; a workspace is one user's space for subscriptions, wordlists
and inbox; "operator" means whoever runs the server and database.

Each row was read from the models and code named in the last column of the table at the end.
Nothing here was measured on a running instance.

## Who can see what

- **The user** sees their own data in the site.
- **Administrators** (the admin at `/admin/`) see accounts, workspace names and members, sources
  (address with credentials removed and the query string hidden), the audit log and the health
  page. They do **not** see wordlists, subscriptions, inboxes, read marks or feed links, and
  cannot sign in as another user. See the
  [administrator guide](../ADMIN_GUIDE.md#what-administrators-cannot-see-and-why).
- **The operator** can read everything: the database, the backups and the container logs. This
  is outside what the site can restrict.

## Stored data

| Category | What is stored | Where | Kept | Who can see it | Export and deletion |
|---|---|---|---|---|---|
| Accounts | Username, email address, display name, time zone, password (as a hash, never the password), staff and superuser flags, join and last sign-in times; the verified-address record kept by the sign-in library | Database tables `accounts_user` and the sign-in library's email table | Until the account is deleted | The user; administrators | Export: account section of "Export my data" (username, email, display name, time zone, join date). Deletion: an administrator deletes the user in the admin; there is no self-service delete in v2.0 |
| Second factor | The authenticator app's secret and recovery codes | Database (sign-in library's authenticator table), **stored in the clear**: a database dump or backup holds the secrets (see the threat model) | Until removed or the account is deleted | The user; nobody else: the admin lists type and dates but never the secret | Not in the export. An administrator can remove them (audit-logged) |
| Workspaces | Name, slug, kind, members and their roles | Database (`accounts_workspace`, membership table) | Until the workspace or user is deleted; a personal workspace goes with its user | Members; administrators (name and members) | Export: workspace name, slug and the user's role. Deleted with the user |
| Wordlists | List names and terms (the words a user filters for), with mode, include/exclude, weight, enabled | Database, per workspace | Until the user deletes them or the workspace goes | Members of the workspace only | Export: all lists and terms. Deleted with the workspace |
| Subscriptions | Label, which source, switches, which wordlists apply. The source holds the feed address, which can carry a secret in its query string | Database, per workspace; the source record is shared between workspaces | Until the user removes it or the workspace goes. Whether an unused source record is deleted afterwards: **not verified** | Members of the workspace. Administrators see the source with the query string hidden | Export: label, kind, address, switches. Deleted with the workspace |
| Articles | Title, link, text and HTML (cleaned) of items that matched, from public feeds | Database, shared between workspaces | An article is deleted when it is in no inbox and no longer in its source's feed. Inbox items: deleted after 90 days (`retention_inbox_days`) and beyond 5000 per workspace (`retention_inbox_max_items`) by default; "recent items" kept 7 days. The daily clean-up runs at 03:15 UTC | Members whose inbox holds the match. Administrators: no | Export: only the number of inbox items. Deleted by the rules above, and with the workspace |
| Inbox marks | Per user and inbox item: when it was read, when it was dismissed | Database | Until the inbox item is deleted or the user is deleted | The user | Not in the export. Deleted with the item or user |
| Feed links | Label, workspace, created, last used (at most once an hour) and revoked times. The token itself is not stored, only a hash | Database | Until the user is deleted. Revoked links stay listed as revoked | The user (token shown once). Administrators: no | Export: label, workspace, times, never the token. Deactivating a user revokes their links |
| Collections | Name and description of each collection; its saved articles (a link to the article, who saved it and when, whether by hand or by a rule and the matched terms, the client note, the source label, the place in the list, and the time of removal while it can be undone); internal comments (author's username at the time and text); who it is shared with and their role; the auto-save rules (name, wordlists, subscriptions) | Database (`library_collection` and related tables), per workspace | Until deleted, or with the workspace. A removed saved article, with its note and comments, is deleted a day after removal (`UNDO_WINDOW`) by the daily clean-up | The workspace's owners and admins, and the people it is shared with, by their role. Comments never leave the site. Administrators: no | Export: the collections of workspaces the user owns or administers (name, description, number of shares, saved articles with title, link, client note and the user's own comments). Deleted with the collection or the workspace |
| Collection feed links | Label, the collection, who created it, created, last used (at most once an hour) and revoked times; the token itself is not stored, only a hash. The feed it opens holds the collection's titles, links, source labels, dates and client notes, never comments | Database (`feeds_feedlink`) | Until the creator is deleted; deleted with the collection (a hand-over revokes them first); revoked links stay listed as revoked | Owners of the collection see label, creator and times (token shown once). **The content is visible to anyone who holds the link**, with no sign-in. Administrators: no | Export: label, workspace, times, never the token. Deactivating the creator revokes their links |
| Contacts | Name, email address, organization of people outside the site who receive digests. They have no account; RSSPhaser does not ask for their consent, the workspace owner is responsible | Database (`digests_contact`), per workspace | Until an owner or admin deletes the contact, or the workspace goes | Owners and admins of the workspace. Administrators: no | Export: the contacts of workspaces the user owns or administers. Deleted with the workspace. A deleted contact's unsubscribe is forgotten with it |
| Digests | Name, schedule, mode, subject, introduction, the collections used, the recipients (a contact on a digest, with the time it unsubscribed) | Database, per workspace | Until deleted, or with the workspace | Owners and admins of the workspace | Export: as for contacts, with the unsubscribe time. Deleted with the workspace |
| Digest runs | A copy of each edition: the window, subject, introduction and the articles as they were (title, link, source label, date, client note, and the first 300 characters of the article's text, which an email shows only when the digest includes summaries) | Database (`digests_digestrun`, `digests_digestrunitem`) | Finished runs (sent or skipped) 730 days by default (`retention_digest_runs_days`, at least 30); drafts and queued runs until finished | Owners and admins of the workspace | Export: the number of runs per digest, not their content. Deleted by age and with the workspace |
| Outbound email log | One row per recipient per run: the recipient's address at queue time, status, attempts, times and a short error. Never the message | Database (`digests_outboundemail`) | Finished rows (sent, failed, needs review) 180 days by default (`retention_email_log_days`, at least 30) | Owners and admins of the workspace see each address, status and error on the delivery-history page of a run. Administrators see only the number of rows (health page) and, for rows held for review, ids, times and a masked address (admin page). Operator: everything | Not in the export. Deleted by age and with the workspace. Deleting a contact blanks the address on its rows and keeps the rest, so history and the daily count stay; unticking a recipient keeps its rows too |
| Unsubscribe | The time a recipient used the unsubscribe link. The link holds a signed number, not an address, and does not expire | Database (on the recipient row) | As long as the digest or the contact exists. The row is kept on purpose, so that an unsubscribe cannot be undone by editing the digest | Owners and admins of the workspace | Export: yes, with the contact's address |
| Vulnerability facts | CVE and GHSA ids with the KEV date and ransomware flag, NVD and GitHub severity and score. Public data from the KEV catalog, NVD and GitHub; no personal data | Database (`articles_vulnerabilityinfo`) | Not pruned (small rows) | Used for every user's badges; administrators in the Django admin | Not in the export |
| Audit log | Time, action, actor's username at the time, target, workspace, **IP address**, small detail (never secrets or content). Failed sign-ins record the account name only when the account exists | Database (`core_auditentry`) | 365 days by default (`retention_audit_days`, at least 30); pruned by the daily clean-up | Administrators (read-only). The user does not see their own entries | Not in the export (the export of data is itself recorded). Entries survive a user's deletion: the username stays as plain text, and the link to the user is cleared. Deleted only by age. Deleting a user is recorded (`user_deleted`, with the username) |
| Sessions | Django session (who is signed in), and the sign-in library's session record with the **IP address and browser name** and the last-seen time | Database | Sessions last 12 hours; expired ones are deleted by the daily clean-up. How soon the sign-in library's own record goes: **not verified** | The user sees their own list at `/accounts/sessions/`; the operator | Not in the export. The user can sign out other sessions. Deleted with the user |
| Rate-limit counters | A counter per action and caller; for visitors who are not signed in the caller is the **IP address** | Database (throttle table and cache table) | Counters older than one hour are pruned by the daily clean-up | Operator only | Not exported. Deleted by age |
| Events | A note that new items matched, with item numbers and the source number; no text | Database | 30 days, processed or not (nothing reads them yet) | Administrators (list in the admin) | Not exported. Deleted by age and with the workspace |
| Alert state | Which alert keys are open and when they were sent | Database | Until overwritten | Operator | Not personal data |
| Email | Your SMTP provider receives the address and message of every invitation, reset, confirmation, alert and digest email, and may keep its own logs | Outside RSSPhaser | Set by the provider | The provider | Ask the provider |
| Logs | JSON lines on the container's standard output: request time, path (feed tokens, reset keys and confirmation keys hidden), status, request ID. The web server's access log includes the connection address, which behind a reverse proxy is the proxy's address | Docker's log store on the host | Depends on the Docker log driver; `compose.v2.yml` sets none, so Docker's own default applies (**not verified** here: check rotation on your host) | Operator | Not exported. Remove by removing the container logs |
| Backups | A complete copy of the database, all categories above | The `backups` volume; copies you make | Newest 14 dumps in the volume; copies off the host as long as you keep them | Operator (dumps are readable only by their owner) | A deletion in the site does **not** remove the person from older backups; they leave when the backups are deleted |

## The user's own export

- A signed-in user downloads a JSON file from account settings ("Export my data"). It is limited
  to 5 downloads an hour and written to the audit log.
- It holds: account details, the workspaces the user belongs to with their role, each
  workspace's wordlists and terms and subscriptions, the number of inbox items, and the user's
  feed links (without tokens).
- For workspaces where the user is owner or admin it also holds the contacts (name, email,
  organization) and the digests (name, schedule in words, mode, subject, introduction, collection
  names, recipients with their unsubscribed state and time, and the number of runs). The format
  is version 3.
- It leaves out secrets (password hash, second-factor data, tokens, sessions), other members'
  details, the audit log entries about the user, read and dismissed marks, and the articles
  themselves (these come from public feeds).

## Practical notes for the operator

- Tell users what the table says about them; the audit log and sessions keep IP addresses, and
  the email provider keeps what you send.
- Deleting a user removes their personal workspace and everything in it at once. It cannot be
  undone except from a backup.
- Backups cannot be edited per person. Keep their retention short, store them where only the
  operator can read them, and restore with care: a restore brings deleted people back.
- Behind a reverse proxy, the sign-in library's own session list and its sign-in limit use the
  connection address (the proxy's), not the forwarded client address; the audit log and the
  throttles of RSSPhaser itself use the forwarded one. See the limits in the
  [operator guide](../OPERATIONS_V2.md#limits-to-know-about).

## Code read for this document

`rssphaser/accounts/models.py`, `rssphaser/accounts/export.py`, `rssphaser/accounts/services.py`,
`rssphaser/core/models.py`, `rssphaser/core/audit.py`, `rssphaser/core/throttle.py`,
`rssphaser/core/net.py`, `rssphaser/core/admin.py`, `rssphaser/sources/retention.py`,
`rssphaser/digests/models.py`, `rssphaser/digests/outbox.py`, `rssphaser/digests/admin.py`,
`rssphaser/digests/contacts.py`, `rssphaser/library/models.py`, `rssphaser/library/items.py`,
`rssphaser/sources/masking.py`, `rssphaser/sources/admin.py`,
`rssphaser/sources/pipeline.py` (events), `rssphaser/articles/models.py`,
`rssphaser/feeds/models.py`,
`rssphaser/feeds/services.py`, `rssphaser/filtering/models.py`, `rssphaser/settings.py`
(sessions, logging), `compose.v2.yml`, `deploy/backup.sh`, and the sign-in library's
`usersessions` model for the IP address and browser name.
