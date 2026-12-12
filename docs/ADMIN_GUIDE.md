# RSSPhaser v2 administrator guide

This guide is for people who manage users and settings inside the site (the Django admin at
`/admin/`). Whoever runs the server, backups and email should read the
[operator guide](OPERATIONS_V2.md) as well.

Words in short: the admin is the management area at `/admin/`; TOTP is a time-based one-time
password (the six-digit codes from an authenticator app); the audit log is the list of
security-relevant actions; a workspace is where one user's (or, later, a team's) subscriptions,
wordlists and inbox live.

Everything here was read from the code (`rssphaser/accounts/admin.py`,
`rssphaser/core/admin.py`, `rssphaser/core/models.py`, `rssphaser/core/quotas.py`,
`rssphaser/core/audit.py`). No screen was opened in a browser while writing, so button wording
may differ slightly from the text in quotes.

## Signing in and the second factor

- Sign in at the normal sign-in page (`/accounts/login/`); `/admin/login/` sends you there.
- Every administrator must use a second factor: a TOTP code from an authenticator app, with 10
  recovery codes. On first sign-in you are sent to a page that sets it up; you cannot use the
  admin or any other page until you have.
- **Set it up at your first sign-in.** Set-up is first come, first served: whoever holds the
  password before a second factor exists can enrol one, and then it is theirs. Do it
  immediately, and store the recovery codes somewhere safe.
- Sessions last 12 hours. Each new session asks for a code again.
- Under **Account settings**, the second-factor page and the session list let you manage your own
  factor and sign out other sessions.

## Inviting users

Sign-up is closed; users are invited.

1. In the admin, open **Users** and choose **Add user** (the page is an invitation form, not the
   usual password form).
2. Enter a username and an email address. The username may not be the same as another one when
   upper and lower case are ignored; the same goes for the email address.
3. Submit. The new account has no usable password.
   - If email is configured and the message goes out, the page says "An invitation was emailed
     to ...". The email names you as the inviter and holds a link.
   - If email is not configured or sending fails, the page shows the link **once**: copy it and
     send it to the person yourself. If you lose it, or it expires, make a new one (below).
4. The link works once and is valid for **3 days**. It leads to a page where the person chooses
   their own password (at least 12 characters, not too common, not all digits, not too like
   their username or email).
5. The invitation is written to the audit log (`user_invited`, noting whether it was emailed).

A person who has not chosen a password yet can get a **new invitation link**: in **Users**, tick
exactly that user and choose the action "New invitation link". The page shows the link once, like
the first one (it is not emailed, even when email is configured, and it is never stored), and
the audit log gets `invitation_link_created`. The action refuses users who already have a
password; for them set a password on their page, or they use "forgot password" when email works.

Links in these emails are always built from `PUBLIC_BASE_URL`, never from the address the
administrator happened to use.

If you invite someone who should be an administrator, open the new user afterwards and tick
"Staff status" (and "Superuser status" if they should have every permission). Tell them to set
up their second factor as soon as they have chosen their password; it is not mentioned in the
invitation email.

## Roles

There are two kinds of role.

**On the instance** (the user's page in the admin):

- **Normal user**: no admin access. Uses their workspace, inbox and feed links.
- **Staff** ("Staff status"): can open the admin and must use a second factor. A staff user sees
  only the admin pages that they were given permissions for (the usual Django permission list on
  the user's page).
- **Superuser** ("Superuser status"): every permission. Superusers who are active and have an
  email address receive the alert emails.
- Only superusers need to be trusted with the whole instance: they can change settings, see
  all users and read the audit log.

**In a workspace** (a role per membership): `owner`, `admin` or `member`. Every user has a
personal workspace in which they are the only member and its owner; that membership cannot be
changed in the admin. In v2.0 no page and no admin form creates a team workspace, and the code
only checks that someone is a member of a workspace, not their role (no page asks for more).

## Deactivating and reactivating users

In the admin, **Users**, tick the users and choose the action:

- **Deactivate selected users and revoke their feed links**: the users can no longer sign in,
  their open sessions end at once, and all their feed links are revoked, so their feed readers
  stop working. You cannot deactivate yourself with this action (it skips you). Each
  deactivation is written to the audit log.
- **Reactivate selected users**: the users can sign in again. **Revoked feed links stay
  revoked.** The user has to create new feed links in their account and update their feed
  readers.

Unticking **Active** on a user's page does the same as the action (sessions end, feed links are
revoked, the audit log gets `user_deactivated`), and ticking it again does what **Reactivate**
does. Changing **Staff status** or **Superuser status** on that page is recorded as
`user_role_changed` with the names of the fields that changed. Setting a password for a user
with the page's "this form" link is recorded as `password_changed`, with you as the actor and the
user as the target.

Deleting a user (the user's page, **Delete**) is different: it removes the user and their
personal workspace with everything in it (subscriptions, wordlists, inbox, feed links). It cannot
be undone except from a backup. The list has no bulk delete action, so each user is deleted from
their own page. **A user whose personal workspace owns collections cannot be deleted**: the page
says "Transfer or delete this user's N collections before deleting the account", and the delete
page answers 403. Ask the user to hand the collections over or delete them (see
[Collections](#collections)); then delete the account. The audit log keeps its entries about the
user: they name the person by the username they had at the time, and each deletion is itself
written to the audit log (`user_deleted`, with you as the actor and the username as the target).

Changing a user's email address on their page replaces the address that they sign in and reset
their password with; the new address counts as verified because you entered it.

## Second-factor resets

A user who lost their authenticator app cannot sign in with a code. You can reset them:

1. In the admin, open **Authenticators**. The list shows each user's factors by type and date,
   never the secrets.
2. Select the user's entries (the app, and the recovery codes) and delete them.
3. The reset is written to the audit log (`second_factor_removed`, with you as the actor and the
   user as the target). Deleting only the app also removes the recovery codes, so an old code
   cannot pass once a new app is set up.
4. Staff users are sent to set up a new second factor at their next page. Others set one up
   again from their account settings if they want one.

Check that the person asking really is the account's owner before you reset anything.

If the **only** administrator lost their second factor, there is nobody to do this in the admin.
The operator resets it from the server with `manage.py reset_second_factor <username>` (see the
[operator guide](OPERATIONS_V2.md#second-factor-for-administrators)); it is audit-logged too.

## Quotas

Limits that stop one account using up the instance. Set in **Instance settings**, group
"Quotas"; **0 means unlimited**.

| Limit | Default |
|---|---|
| Subscriptions per workspace | 200 |
| Wordlists per workspace | 50 |
| Terms per wordlist | 500 |
| Feed links per user (active ones) | 20 |
| Collections per workspace | 100 |
| Auto-save rules per workspace | 50 |
| Contacts per workspace | 500 |
| Digests per workspace | 20 |
| Recipients per digest (not counting unsubscribed ones) | 50 |
| Digest emails per workspace per day (UTC day) | 500 |

- A user at the limit sees a message naming the limit when they try to add more.
- Lowering a limit removes nothing: what exists stays, and only new additions are refused.
- Bulk actions (adding many terms, importing an OPML file, the starter pack) stop adding at the
  limit and report how many items were skipped because of it. An OPML feed the workspace already
  has is not skipped: it needs no room.

## Collections

- The feature is **off by default**. Tick **Collections enabled** under Instance settings,
  **Features**, to turn it on. While it is off, every collection address answers "not found", the
  menu entry and the inbox save controls are hidden, and auto-save rules are not evaluated.
- Two quotas apply per workspace (see Quotas): collections (100) and auto-save rules (50).
- Collection owners share collections with other active users and hand them over. You cannot see
  collection content in the admin, and there is no admin page for it. Sharing, role changes,
  unsharing and handing over are written to the audit log.
- Deleting or handing over a collection also deletes the auto-save rules that save into it.
- Deleting a user is refused while their personal workspace owns collections or digests (see
  [Deactivating and reactivating users](#deactivating-and-reactivating-users)). Deactivating is
  not affected.
- Removed articles are deleted by the daily clean-up one day after removal. An article that a
  collection holds is never deleted by the clean-up.
- A collection owner can create feed links to a collection (anyone holding the address reads its
  titles, links and client notes). They are audited by number only (`feed_link:<id>`), as inbox links are too.
  An administrator cannot see them. Links are revoked on hand-over, and deleted with the
  collection.
- Adding an article by link fetches the page from the server: 20 uses in 10 minutes per user,
  through the same safe client as sources (no private addresses).

## Vulnerability sources (KEV and NVD)

Two source types bring in vulnerability data. Both are **off by default**: tick the
CISA KEV or NVD source type under Instance settings, **Features** (the fields
`adapter_cisa_kev_enabled` and `adapter_nvd_enabled`).

- **KEV** is polled for the whole instance as soon as it is switched on, even when nobody has
  subscribed (the scheduler creates the one source itself on its next tick, then polls it at most once an
  hour). The catalog's
  exploited-vulnerability flags are what put the **Actively exploited** badge and the priority
  bonus on articles of every workspace, so they are kept up to date whether or not a workspace
  reads the KEV items. Switching it off stops the polling; badges already stored stay.
- **NVD** is polled only for sources a user has added. It supplies severities for the badges.
- **`NVD_API_KEY`** is optional (also read from `NVD_API_KEY_FILE`). Without it NVD allows few
  requests, so the adapter waits 6 seconds between them; with it, 1 second. Request one free from
  NVD. The key is sent only to `services.nvd.nist.gov`, in the `apiKey` header, and dropped if
  NVD redirects elsewhere; it never appears in errors or the source page.
- A source that says "NVD rate limit or refusal (HTTP 403, 429 or 503)" was refused by NVD. 403
  is how NVD answers a client over its rate limit; it can also mean an invalid or revoked key
  (**not verified**). The source waits for NVD's `Retry-After`, or 10 minutes when NVD gives
  none, and tries again. Fix a bad key by changing the variable and restarting.
- **Live check.** The workflow "Live adapter check" (`.github/workflows/live-check.yml`) runs
  weekly and by hand, and fetches the real GitHub, KEV and NVD services once. It fails when a
  record is skipped as unreadable, the KEV catalog yields nothing, NVD returns no items for its
  window, or a page is over the size cap. Add the repository secret `NVD_API_KEY` to check the
  keyed path; without it the keyless path is checked. Until its first green run the KEV and NVD
  field names are not verified against the live services.

## Digests

A digest emails the articles of some collections to contacts: people outside the site. Users read
how to use them in the [user guide](USER_GUIDE.md#digests-and-contacts). This part is about what
you control.

### The switch

- The feature is **off by default**. Under Instance settings, **Features**, tick **Digests
  enabled**. It also needs **Collections enabled**: with collections off, digests are off too.
- While it is off, every digest and contact address answers "not found", the menu entry is
  hidden and the scheduler's mail jobs do nothing. Two exceptions: emails already queued are not
  deleted, and the unsubscribe link in an email already delivered keeps working.
- Only owners and admins of a workspace manage its digests and contacts.

### Pause switches

- **Digest sending paused** (Instance settings, **Email**) stops all sending on the instance:
  the outbox sends nothing. Queued emails wait and go out when you untick it; nothing is lost.
- **Digests paused** on a workspace (admin, **Workspaces**) does the same for one workspace, and
  also stops its digests from making new drafts and sending reminders. Nothing is lost either.
  Pausing or unpausing is recorded in the audit log.
- Disabling one digest stops its future runs but does not stop emails already queued. To hold
  those, use a pause switch.

### Quotas and send rate

- The quotas are in the table under [Quotas](#quotas): contacts, digests, recipients and emails a
  day. The daily count is the emails queued for the workspace since 00:00 UTC. Unsubscribed
  recipients are not counted as recipients and are not mailed. Unticking a recipient or deleting
  a contact keeps its past emails in the count.
- **Known limit:** deleting a digest deletes its runs and emails (the owner's intent), so they
  stop counting toward the day. A user who deletes and recreates digests could send more than
  the daily limit in one day. The limit on digests per workspace and the audit log (which
  records each deletion) are the safeguards; lower **Digests per workspace** if this matters.
- An approval that would pass the daily limit is refused with a message. An automatic digest
  stays a draft instead, and the owners get an email.
- **Digest emails per minute** (Instance settings, **Email**, default 60) is the most that start
  sending in any rolling minute. The outbox job runs every 30 seconds and sends what the budget
  allows.
- A test send is limited to 10 an hour per caller, and the public unsubscribe page counts only
  invalid links: 30 in 10 minutes per caller. Valid links are never limited.

### Retention

Under Instance settings, **Retention** (the daily clean-up at 03:15 UTC applies them):

- **Email log**: finished outbound email rows (sent, failed or needs review) are deleted after
  180 days by default, at least 30. Rows still pending or sending are never deleted.
- **Digest runs**: finished runs (sent or skipped) are deleted after 730 days (2 years) by
  default, at least 30. Drafts and queued runs are never deleted.

### The mailer and the sender

- Digest emails use the mailer alias `digests`. Notices to owners (a draft waits, a reminder,
  a held draft) use the default mailer.
- Set the digest mailer with `DIGEST_EMAIL_HOST`, `DIGEST_EMAIL_PORT`, `DIGEST_EMAIL_HOST_USER`,
  `DIGEST_EMAIL_HOST_PASSWORD` (or `DIGEST_EMAIL_HOST_PASSWORD_FILE`), `DIGEST_EMAIL_USE_TLS` and
  `DIGEST_EMAIL_USE_SSL`. Each one you leave out uses the `EMAIL_*` setting of the same name, so
  with none set, digests go through the normal mailer. See the
  [operator guide](OPERATIONS_V2.md) for the other settings.
- **From** is always the instance address (`DEFAULT_FROM_EMAIL`), with the display name
  "<brand> via RSSPhaser". **Reply-To** is the owner or admin the digest names, when that person
  is active and has an address. Digest subjects carry no "[RSSPhaser]" prefix.
- Every email has `List-Unsubscribe` and `List-Unsubscribe-Post` (one-click, RFC 8058) headers.
- **SPF, DKIM and DMARC**: because From is the instance address and not the owner's, mail
  providers check your domain. Publish SPF for the sending host, sign with DKIM, and set a DMARC
  policy for the domain of `DEFAULT_FROM_EMAIL` so that all three align with it. Replies still
  reach the owner through Reply-To. **Not verified:** this was not tried with a real provider.

### Health and alerts

- The health page has an **Email queue** section: **Waiting to be sent**, **Failed in the last 24
  hours** (rows that gave up; recipients who unsubscribed are not counted) and **Held for
  review**.
- Two alerts use those numbers: **Digest emails need review** (any held row) and **Digest emails
  are failing** (any failure in the last 24 hours). They are sent like the other alerts (see the
  [operator guide](OPERATIONS_V2.md#alerts)).
- A failed send is tried again up to three times, after 2, 10 and 30 minutes. After the fourth
  failure the row is marked failed.

### Emails that need review

- A row that has been **sending** for 15 minutes becomes **needs review**: the server may have
  stopped after the provider accepted the message, so nobody knows whether it went out.
- A needs-review row is **never sent again automatically**. Check your mail provider's log for
  that message and decide.
- In the admin, open **Digests**, **Outbound emails**. The page lists only rows held for review,
  with ids, times, the attempt count and a masked address ("a***@example.test"): no digest
  content. Select rows and choose **Mark as sent (it went out)** or **Mark as failed (it did
  not go out)**. Each row is recorded in the audit log by number, and a run that was waiting
  only for them is closed. Rows cannot be added, edited or deleted there.
- The alert stays open until no row is held for review, so closing the rows clears it.

### Deleting users and the audit log

- A user cannot be deleted while their personal workspace owns collections or digests: the
  change page says how many. Transfer or delete them first.
- The audit log records a draft approved, skipped, sent now, a test sent, and a digest or contact
  deleted, a workspace's digests paused or resumed, and a held email marked as sent or failed.
  Each is named by number, never by name or address.

## Instance settings

Admin, **Instance settings** (one row; it cannot be added or deleted). Groups and defaults:

- **Polling**: poll interval in minutes (default 15, at least 1); the flood guard (default 200),
  a cap on how many matching new items one poll of one source
  may add to inboxes; the rest are skipped and counted.
- **Retention**: delete inbox items after N days (default 90); keep at most N inbox items per
  workspace (default 5000); keep recent items for N days (default 7); keep audit entries for N
  days (default 365, at least 30); keep the digest email log for N days (default 180, at least
  30) and finished digest runs for N days (default 730, at least 30). Each value must be at
  least 1: 0 is refused (there is no "off"). The scheduler applies these once a day at 03:15 UTC.
  Events are deleted after 30 days; this is fixed.
- **Quotas**: see above.
- **Security**: "Require second factor". Administrators always need one; tick this to ask it of
  every user. Users without one are then sent to set it up at their next page.
- **Features**: turn the RSS source type on or off (default on) and the GitHub advisories
  source type on or off (default off), and the same for the CISA KEV and NVD source
  types (default off; see [Vulnerability sources](#vulnerability-sources-kev-and-nvd)); **Collections enabled** and **Digests enabled**, each on
  or off (default **off**); and the "legacy feed user" (the user whose personal workspace the old
  `/feed.xml` address serves; the address answers 404 when none is set or that user is inactive).
- **Email**: **Digest sending paused** and **Digest emails per minute** (see [Digests](#digests)).
- **Scheduler**: the last heartbeat time, read-only.

Saving writes an audit entry that lists the **names** of the fields you changed, not their
values.

- Action **Send a test email to myself**: select the settings row on the list page and choose it.
  It sends one message to your own address and says whether it worked (the reason for a
  failure is in the `web` log; needs `EMAIL_HOST`
  configured on the server and an email address on your account). Each use is written to the
  audit log.

## The health page

- **Instance health** is at `/admin/health/` and is linked from the Instance settings page.
- It shows: scheduler status and last heartbeat (stale after 180 seconds), the process holding
  the scheduler lease, the last poll, the number of sources (this includes the source that holds
  articles added by link, see below); **failing sources** (5 or more failed
  polls in a row, with the last error); whether polling is overdue; whether backups are
  working, with the last success and failure; and whether email is configured.
- The alert emails come from the same report. Read what each one means and what to do in the
  [operator guide](OPERATIONS_V2.md#alerts).
- Under **Sources** in the admin you can open any source (address with passwords hidden) and
  delete a broken one. Sources are shared between workspaces; deleting one removes it for every
  subscriber. A source with saved articles cannot be deleted: a collection holds them, so Django
  answers with its "protected objects" page and lists them. The articles added by link all belong
  to one source of kind `link` with no address; it appears in this list, counts in the health
  page's number of sources, and is never polled.

## The audit log

- Admin, **Audit entries**. It is read-only: nobody, not even a superuser, can add, change or
  delete entries in the admin. Entries are removed only after the retention period.
- Each entry has the time, the action, who did it, the target, the workspace, the IP address
  and some detail. Filter by action or date; search by actor or target.
- The IP address is the client address as the reverse proxy reports it (see
  `TRUST_PROXY_HEADERS` in the [operator guide](OPERATIONS_V2.md#client-addresses-and-trust_proxy_headers)).
  It is personal data and is deleted with the entry.
- Actions recorded: sign in, failed sign in, sign out, password change and reset, email change,
  second factor added, removed and failed (a wrong code, without the code), recovery code used,
  user invited, invitation link created, deactivated, reactivated, deleted and role changed,
  instance settings changed, feed link created and revoked, data exported, test email sent,
  collection shared, share role changed, collection unshared and collection handed over, digest
  approved, skipped, sent now, test sent and deleted, contact deleted, workspace digests paused
  or resumed, and held email marked as sent or failed. A collection, digest
  or contact is named by its number there, not by its name.
- A failed sign-in for a name that is not an account records no name, so typed passwords or
  mistyped names never end up in the log. Details never hold secrets or workspace content.
- Kept 365 days by default (see Retention above).

## What administrators cannot see, and why

- **Workspace content is not in the admin.** There is no admin page for inbox items, articles,
  wordlists, subscriptions or feed links, and there is no way to sign in as another user. The
  design reason: a user's subscriptions and wordlists show what they care about, and the
  administrator's job (accounts, limits, health) does not need it. This also means a hostile or
  curious administrator account cannot browse other people's data through the site.
- **What you do see** about users: username, email address, display name, time zone, role
  flags, and when the account was created and last signed in (Django's user page). About
  workspaces: name, kind and members. About sources: kind, masked address, status and errors.
- Feed link tokens are stored only as hashes and are shown to the user once; nobody can read a
  link back, and the data export a user can download leaves them out.
- Second-factor secrets are not shown in the admin.
- **This is a limit of the site, not of the server.** Whoever can open the database, the backups
  or a shell on the server (the operator) can read everything. Treat the operator role and the
  backups as fully trusted, and keep dump files private (mode 0600, as the backup script writes
  them).
- Users can download everything about themselves from their account settings ("Export my data");
  a download is written to the audit log. See the
  [privacy data map](security/privacy-data-map.md).
