# RSSPhaser v2 user guide

This guide is for people who use the site: you add sources, write wordlists and read the
articles that match. People who run the server read the [operator guide](OPERATIONS_V2.md);
people who manage users read the [administrator guide](ADMIN_GUIDE.md).

Everything here was read from the code (`rssphaser/articles`, `filtering`, `sources`, `feeds`,
`accounts`) and its templates. No screen was opened in a browser while writing, so button
wording may differ slightly from the text in quotes.

Words in short:

- A **source** is a place that publishes articles: a feed (RSS is Really Simple Syndication;
  Atom is its sister format) or an advisory stream. You **subscribe** to a source.
- A **wordlist** is a set of terms. An article reaches your inbox when your wordlists match it.
- Your **workspace** is your own space for sources, wordlists and inbox. Pages of other
  people's workspaces answer "not found".
- A **feed link** is a private address that shows your inbox in a feed reader.
- A **collection** is a named set of saved articles that you keep, comment on and can share
  (see [Collections](#collections)).
- OPML (Outline Processor Markup Language) is the file format feed readers use to swap lists of
  feeds. JSON (JavaScript Object Notation) is a plain-text data format.

The main menu has: **Inbox**, **Overview**, **Sources**, **Wordlists**, **Feed links**,
**Account** and **Sign out**. **Collections** and **Digests** appear only when an administrator
has turned the features on (both are off by default).

## Getting started

- You get an account by invitation from an administrator (the site has no sign-up page). Follow
  the link in the invitation; see the [administrator guide](ADMIN_GUIDE.md#inviting-users).
- The **Overview** page lists four steps: add your first source, create a wordlist, copy your
  private feed link, read your inbox.
- With no sources yet, the page offers **Add starter sources**: a ready-made set of security
  news sources and keywords.

## The inbox

- The inbox lists the articles that match your wordlists, **newest first** (by the article's
  date; articles without a date come last), 50 to a page. A badge shows how many are new.
- Each row shows the title, the source's name, how long ago, a **score**, and the **matched
  terms** as small chips.
- Click a title to open a preview beside the list; **Open original** goes to the article's own
  page.
- Per article: **Mark read** and **Dismiss** (and **Undo** right after). Tick several rows and
  use the bar above the list to mark or dismiss them together. Read and dismissed marks are
  yours alone.
- A dismissed article leaves your inbox.
- Filters: **Search** (in title and text), **Source**, **Wordlist**, **Date** (any time, last
  day, last 7 days, last 30 days) and **Unread only**.
  - The wordlist filter shows the articles of the sources that use that list; an article does
    not record which list matched it.
- **Order** can be **Newest first** or **Highest priority first**. Priority is the item's score
  plus a bonus, then newest first among equals. The bonus is 10 for an article of a
  vulnerability in the CISA KEV catalog (`KEV_BONUS`) and 5, 3, 1 or 0 for a critical, high,
  medium or low severity (`SEVERITY_BONUS`); the **score** shown on the row already includes it.
  A new bonus (for example a CVE that joins KEV later) is applied within an hour: the hourly
  sweep covers the articles fetched in the last 90 days.
- **Badges** show on a row when the instance knows the article's CVE or GHSA id: **Actively
  exploited (KEV)** and **Critical**, **High**, **Medium** or **Low**. NVD's severity wins over
  GitHub's. The preview adds the date it joined the catalog and "Known ransomware campaign use".
  No id, no badge.
- **Also reported by N sources** appears when another source of your workspace reported the same
  thing: the same page address, or the same CVE or GHSA id. Only items matched in the last 30
  days count, items of the same source never group, and an item that names more than 3 ids (a
  round-up) groups by address only. The preview lists up to 10 of the other items. Nothing is
  hidden or merged; the inbox still shows every item.
- Keys: `j` and `k` move, `o` opens the preview, `r` marks read, `d` dismisses.
- Articles that were imported from an older RSSPhaser (v1) show no matched terms: v1 did not
  keep them.
  They arrive in the inbox as unread.
- The inbox is trimmed by the instance's retention settings (by default inbox items older than
  90 days go, and at most 5,000 are kept per workspace).

## Sources

Open **Sources** to see yours, each with its health: **Working**, **Failing** or **Not polled
yet**, when it was last polled and how many new items it brought.

### Add a source

- Choose **Add a source**, pick the type and fill in the form.
  - **RSS or Atom feed**: the feed address. **Look for feeds on this page** lets you type a web
    page address instead; it fetches that page once to find feeds.
  - **GitHub Security Advisories**: filters (advisory type, ecosystem, severity; choose an
    ecosystem or a severity). An administrator must switch this type on; it is off by default.
  - **CISA Known Exploited Vulnerabilities (KEV)**: no settings. An item per catalog entry added
    in the last week (never older than 30 days). **Keep every item** is the usual choice, since
    the catalog is a short list of vulnerabilities worth reading. An administrator must switch
    this type on; it is off by default.
  - **NVD CVE API**: an optional severity filter. An item per CVE modified since the last poll
    (the first poll looks back 7 days), with its severity, CVSS score and affected products in
    the text. The filter uses the CVSS 3 rating, so it leaves out CVEs rated only with CVSS 4.0
    or 2. It carries many CVEs, so keep your wordlists or the severity filter tight. An
    administrator must switch this type on; it is off by default.
- Subscribing does not contact the address. The scheduler polls the source soon after, and the
  first poll also files the matching articles the source already had (the "backfill").
- Addresses that point at private or internal networks are refused, and addresses with a user
  name or password are not supported.
- Sources are shared between workspaces and fetched once; the polling interval is set by the
  administrator (15 minutes by default).

### Change a source

On the source's page:

- **Polling enabled**: off keeps the source but stops new articles from reaching your inbox.
- **Also apply my general list**: on by default; off means only the lists attached below are
  used.
- **Attach another wordlist** and **Attached wordlists**: add lists for this source only.
- **Keep every item**: skips filtering, for catalogues such as a government vulnerability list.
  Off by default.
- **Test against the last 7 days** (**Run test**): shows what the source's rules would have
  kept of its last 7 days of items.
- **Unsubscribe**: removes the subscription and keeps the articles already in your inbox.

### Import and export (OPML)

- **Import feeds** takes an OPML file of at most 1 MB. A feed you already have is not added
  twice.
- **Export OPML** downloads your RSS subscriptions for another reader.
- Adding stops at your workspace's limit (200 subscriptions by default) and reports how many
  were skipped.

## Wordlists

Open **Wordlists**. Terms decide which articles reach your inbox.

### The lists

- The **General list** exists from the start. It is applied to every source that has "Also
  apply my general list" on. It cannot be renamed or deleted.
- **Create wordlist** makes another list. Attach it to the sources that should use it (on the
  source's page). Deleting a list removes its terms and detaches it; the places that used it
  keep working without it.
- **Used by** on a list shows which sources apply it. Defaults: 50 lists per workspace and 500
  terms per list (administrators can change them).

### Terms

Each term has:

- **Term**: the text. It needs at least one letter or digit. There are **no regular
  expressions**: matching is literal. It ignores letter case and treats look-alike forms (for
  example full-width letters) as the same.
- **Mode**:
  - **word**: matches the term as a whole word. The characters on both sides must not be
    letters or digits, so `patch` matches "patch Tuesday" but not "dispatch".
  - **contains**: matches anywhere inside a word too.
- **Kind**: **include** or **exclude** (see below).
- **Weight**: 1 to 10, default 1.
- **Enabled**: switch a term off without deleting it.

Terms are looked for in the article's title and text.

### How an article is kept

- A list keeps an article when **at least one of its include terms matches** and **none of its
  own exclude terms** does.
- An exclude term only cancels a match of **its own list**. Another list can still keep the
  article.
- A source uses its lists together (the general list first, if on, then the attached ones).
  The article is kept when any of them keeps it.
- With **Keep every item** on, no filtering happens.
- A list with no include terms matches nothing.
- The **score** shown in the inbox is the sum of the weights of the distinct matched terms. The
  chips are those terms.

### Add terms in bulk

**Bulk paste** takes one term per line, with an optional weight after a colon: `ransomware:3`.
Lines that cannot be saved are reported; valid lines beyond the list's limit are skipped and
counted.

### Test against the last 7 days

On a list's page, **Test against the last 7 days** (**Run test**) uses only this list on the
titles and excerpts of the last 7 days of the sources you subscribe to (the newest 5,000
items). It shows how many were examined and matched, and up to 20 examples. Use it before you
rely on a change.

## Collections

Collections are on only when an administrator has turned them on; until then the menu entry, the
save controls in the inbox and every collection address are missing ("not found").

### Create and save

- Open **Collections**. Owners and admins of the workspace can create a collection (a name and an
  optional description). Names are unique in a workspace, ignoring case.
- In the inbox, open an article's preview, choose a collection under **Save to**, add an optional
  **Note for the client** and press **Save**. The bar above the list saves the ticked rows at
  once. The choice lists every collection you may edit, also those of other workspaces.
- The inbox filter **Saved only** shows the articles that one of the workspace's collections
  holds. A saved article is never deleted by the clean-up, even after its inbox item is.
- Saving the same article twice does nothing, except that a new note replaces the old one.

### Roles

| Who | Role | Can |
|---|---|---|
| Owner or admin of the collection's workspace | owner | everything below, and manage shares, rules, name and deletion, and hand the collection over |
| Member of the collection's workspace | editor | read, add and remove articles, edit client notes, comment |
| Someone it is shared with as **Viewer** | viewer | read only |
| Someone it is shared with as **Editor** | editor | as above |
| Everyone else | none | the pages answer "not found" |

### Client note and comment

- The **client note** belongs to the article in that collection. It is the text meant for the
  client and **may go into digests** (a later release).
- A **comment** is internal team discussion. It shows who wrote it and when, and it **never
  leaves the site**: no email or digest carries it. You can delete your own; an owner can delete
  any.
- Each item has **Edit note** and **Comment**. **Up** and **Down** change the order, and
  **Move** sends the article to another collection you may edit.

### Remove and undo

- **Remove** takes an article out of the list at once and shows **Undo** on the next page.
- The row is kept for 24 hours; the daily clean-up deletes it after that. A removed article
  counts nowhere (not in the item count, not in the export).
- Saving the same article again by hand or by link puts it back. A rule never does: a person
  removed it on purpose.

### Add by link

- On a collection's page, **Add an article by link** takes a web address (http or https, no
  user name or password in it) and an optional client note. The site fetches the page once and
  keeps its title and description as an article.
- Fetching goes through the same safe client as sources: private and internal addresses are
  refused. You can add 20 links in 10 minutes.
- A link that is already in the collection is not added twice.

### Auto-save rules

An owner can add rules under **Auto-save rules** in the collection.

- A rule has a name, one or more of the workspace's **wordlists**, an optional source scope
  (empty means every source) and **Match in**: title only, or title and body.
- Each new inbox item of the workspace that a rule matches is saved into the collection, with the
  rule and the matched terms recorded. Rules run when new articles are stored.
- **Apply to last 7 days** runs one rule over the items matched in the last 7 days (10 uses in
  10 minutes). **Turn off** and **Delete** stop it; articles it saved stay.
- A workspace can have 50 rules by default.

### Sharing and handing over

- An owner opens **Share**, enters a user name or an email address of an active user and
  chooses **Viewer** or **Editor**. People who are already members of the workspace need no
  share. Change a role or **Stop sharing** any time; it takes effect on the next page they load.
- The shared collection shows under **Shared with you** in the other person's list. Sharing does
  not send an email. It is written to the audit log.
- **Hand over ownership** gives the collection to someone it is shared with. It moves into their
  personal workspace, you stay an **Editor**, your auto-save rules for it are deleted,
  and both of you get an email. The new owner cannot already have a collection of that name.
- A collection owned by a personal workspace goes away with the user: an administrator cannot
  delete an account that still owns collections. Hand them over or delete them first.

### Feed links for a collection

An owner of a collection can give a partner a private feed of it, no account needed.

- Open the collection and go to **Feed links** (owners see this section; editors and viewers do
  not). Give the link a label and **Create link**.
- The address (`https://<site>/f/<token>/rss.xml`) is **shown once**, on the page you land on.
  Copy it then; make a new link if you lose it. Treat it like a password.
- The feed holds the collection's 200 newest saved articles: the title, link, source label, the
  date it was saved and **the client note**. Comments and the article's own text are never in
  it. Anyone with the address sees all of that.
- The list shows each link's label, who created it, when, and when it was last used. **Revoke**
  stops it at once.
- A link also stops working, with no message, when the collection is switched off for the
  instance, or when its creator is no longer an owner or admin of the workspace. Handing the
  collection over revokes its links, and deleting the collection deletes them.
- Links count toward your 20 active feed links.

## Digests and contacts

A **digest** is an email that sends the articles saved in some of your collections to
**contacts**: people outside the site who never need an account. Digests are on only when an
administrator has turned on both **Collections enabled** and **Digests enabled**; until then every
digest and contact address answers "not found" and the menu entry is missing. Only owners and
admins of a workspace manage digests and contacts; everyone else gets "not found".

### Contacts

- Open **Digests**, then **Contacts**. A contact has a name, an email address and an optional
  organization.
- An address is unique in a workspace, ignoring case.
- Deleting a contact removes it from every digest. Its rows in the sending log stay, as a count
  of past emails, but lose the address, so no personal data is kept. An email of that contact
  that has not gone out yet is not sent. Deletions are recorded in the audit log by number,
  never by name or address.
- Deleting a contact also forgets that it unsubscribed: if you add the same address again, it is
  a new contact and receives the digests you choose for it. Only add someone back when they
  have asked to hear from you again.

### Create a digest

- Open **Digests**, then **New digest**. Choose a name, the **collections** it draws from, the
  **recipients** (your contacts), the schedule, the mode, the subject and an introduction.
- A digest can only use collections of its own workspace. Names are unique in a workspace.
- **Schedule**: only when sent by hand, every day, every week on a weekday, or every month on a
  day of the month. A day 31 in a shorter month means the last day. The send time is read in
  the digest's own time zone, which starts as yours.
- The editor shows the next send time in words, for example "Every Monday at 08:00 (UTC)".
- **Include article summaries**: when on, each article shows the first 300 characters of its
  plain text. When off, only the title, link, source, date and your note appear.
- **Replies go to**: an active owner or admin of the workspace. Replies to the email reach them.
- A digest with no collection cannot be turned on. **Turn off** stops future runs; emails that
  were already queued still go out. Deleting a digest also deletes its runs and queued emails.
  Its emails then stop counting toward the daily email limit, which is why the number of
  digests per workspace is limited too.
- Unticking a recipient takes it off the digest from then on. Emails of earlier runs stay in the
  delivery history and keep counting toward the daily limit. A queued email to a recipient you
  unticked is not sent.
- When a collection leaves the workspace (it is deleted or handed over), it is taken off the
  digests that use it. A digest left with no collection is turned off; after a handover, every
  digest that used the collection is turned off, so nobody is mailed unexpectedly.

### Placeholders

In the subject and the introduction you may write three placeholders:

- `{contact_name}`: the recipient's name.
- `{period}`: the dates the digest covers.
- `{count}`: the number of articles in the email.

Any other text in braces stays as you typed it. In a preview, `{contact_name}` shows a sample
name; in a test send it shows your own name.

### Modes: review or automatic

- **Review** (the default): at each scheduled time the digest makes a **draft** of the new
  articles and tells the owners and admins by email. Nothing is sent until someone approves.
  A draft that is 48 hours old and has no reminder yet gets one reminder, whether or not anyone
  opened it. Drafts of a digest that is off, or of a paused workspace, get none.
- **Automatic**: the draft is approved at once and the emails are queued without review. If the
  workspace has reached its daily email limit, the draft stays a draft and the owners are told.
- A digest never sends the same saved article twice.
- A digest with no new articles makes no draft.
- The first run of a new digest has no start date: it takes the articles already saved in the
  chosen collections, the oldest first, up to 200. Check the first draft with care, or save the
  collections' articles after creating the digest. A collection with many old saves sends that
  backlog 200 per period, oldest first.
- An email holds at most 200 articles. When more are waiting, the run takes the oldest 200 and
  the rest go in the next run, so none is lost. A draft nobody approved also stops at 200:
  approve or skip it before more articles join it.

### Review a draft

- The badge in the menu counts drafts that wait. Open one from **Digests**.
- Under **Articles**, untick an article to leave it out, tick it again to put it back, and use
  **Up** and **Down** to change the order. These changes and the preview update in place,
  without reloading the page. Without scripts, tick or untick and press **Save**.
- Edit the **introduction** of this draft and save it.
- The frame shows the email as recipients would see it. **Send test to me** emails the draft to
  your own address only (limited to 10 test emails an hour).
- **Skip this period** sends nothing for these articles and the next run starts after them.
- **Approve, send** queues one email per recipient. Pressing it twice never queues twice. If
  articles joined the draft after you opened the page (a scheduled run merged them in), the
  approval is refused with "This draft changed since you opened it": check the new articles and
  approve again. After approval the page lists each recipient with its status: pending,
  sending, sent, failed or needs review. The message after approving says what happened: the
  emails are queued, nothing was included so the period was skipped, or nobody is subscribed.
- On the digest's page, **Preview** shows what the next email would hold, **Send a test to me**
  sends it to you only, and **Send now** freezes what is new and approves it in one step. **Send
  now** first asks you to confirm, and shows how many recipients it will email.
- Articles you removed from a collection, or that a collection no longer holds, are checked
  again and dropped before the emails are queued.

### Branding

Under **Account**, **Branding** (one per workspace you manage) sets what recipients see:

- a **brand name** (the workspace name when empty), shown in the email and in the sender name
  "<brand> via RSSPhaser";
- an **accent colour** for the header, headings and links;
- a **footer** text of up to 1000 characters;
- a **logo**, PNG or JPEG up to 200 KB.

### Unsubscribe

- Every email has an **Unsubscribe** link and the mail headers that let mail programs unsubscribe
  in one click. No sign-in is needed.
- An unsubscribed recipient stays on the digest, listed as "(unsubscribed)", and is never
  mailed again. Ticking or unticking the contact in the editor does not undo it.
- The link keeps working while digests are switched off and does not expire.
- v2.2.0 has no way to subscribe again.

### What is never emailed

- Internal comments never appear in an email, a preview or a draft.
- Upstream HTML never reaches an email. A summary is plain text, cut at 300 characters, and only
  when you ticked **Include article summaries**.
- A link that is not a plain http or https address is left out: the title shows without a link.
- There are no tracking pixels and no rewritten links.

## Feed links

A feed link lets a feed reader (or a chat tool) read your inbox without signing in.

- Open **Feed links** (also under **Account**). Choose the workspace, give the link a label and
  **Create link**.
- The address looks like `https://<site>/f/<token>/rss.xml`. It is **shown once**: copy it
  straight away. If you lose it, make a new one.
- Treat it like a password: anyone with the address can read your feed. **Revoke** a link to
  stop it working; a revoked address answers "not found".
- The list shows each link's label, workspace, when it was created and last used, and whether
  it is revoked. You can have 20 active links by default.
- The feed holds the 200 newest articles of that workspace. Readers that send back the feed's validator get a
  short "not modified" answer when nothing changed.

## Account and settings

Open **Account**. It leads to:

- **Profile**: your display name and time zone.
- **Email address**: change it; the new address must be confirmed first, and the old one stays
  until then.
- **Password**: choose a new one. Your other sessions are signed out.
- **Second factor**: an authenticator app and 10 recovery codes. Administrators must use one;
  an administrator can also require it of everyone. If you lose your app, ask an administrator
  to reset it (see [second-factor resets](ADMIN_GUIDE.md#second-factor-resets)).
- **Sessions**: where you are signed in, and sign out everywhere else.
- **Feed links**: see above.
- **Export my data**: downloads a JSON file.

### Your data export

The file holds, for your account and each workspace you belong to:

- your user name, email address, display name, time zone and join date;
- every wordlist with its terms (term, mode, kind, weight, on or off);
- every subscription (label, type, address with the query part removed, on or off, which
  lists it uses);
- the **number** of items in each inbox (not the articles themselves);
- every collection of your workspaces: name, description, the number of shares (not with whom),
  and its saved articles (title, link, client note, when added, how: by hand, rule or link)
  with **your own** comments only (removed articles are left out);
- for workspaces you own or administer, your **contacts** (name, email address, organization) and
  your **digests**: name, schedule in words, mode, subject, introduction, collection names, each
  recipient's address with whether it unsubscribed (and when), and how many runs the digest has
  had. The sending log is not included;
- under `shared_with_me`, the name and your role of each collection others shared with you;
- your feed links' labels and dates.

It never holds a feed link's address or token, a password, a second-factor secret, a session or
anything about other users. What the site stores about you is listed in the
[privacy data map](security/privacy-data-map.md).
