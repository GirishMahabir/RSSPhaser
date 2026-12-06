# RSSPhaser v2 mockups

Clickable static pages for maintainer sign-off (design `docs/V2_DESIGN.md`, sections 3.5, 3.9, 3.10 and 4).
Open `docs/mockups/index.html` from a checkout in any browser; no server needed.

- Pages: Inbox, Source detail, Wordlist test, Collection, Digest editor, Draft review.
- Plain HTML, no JavaScript and no inline styles, so they also respect the strict CSP. Buttons do nothing.
- Styling comes from `rssphaser/static/css/app.css` (the real design system) plus `mockups.css` for mockup-only components (chips, drawer, tabs, preview pane). Those move into `app.css` when the real screens are built.
- All names and data are fictional.
