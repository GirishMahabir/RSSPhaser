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
- OPML (Outline Processor Markup Language) is the file format feed readers use to swap lists of
  feeds. JSON (JavaScript Object Notation) is a plain-text data format.

The main menu has: **Inbox**, **Overview**, **Sources**, **Wordlists**, **Feed links**,
**Account** and **Sign out**.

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
- your feed links' labels and dates.

It never holds a feed link's address or token, a password, a second-factor secret, a session or
anything about other users. What the site stores about you is listed in the
[privacy data map](security/privacy-data-map.md).
