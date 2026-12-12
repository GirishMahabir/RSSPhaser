# Writing a source adapter

A source adapter teaches RSSPhaser a new kind of source. RSS and Atom feeds and GitHub Security
Advisories are adapters. This guide is for developers. It shows the interface, how adapters are
found, a small working adapter with its test, and what to know about trust.

Words in short: RSS is Really Simple Syndication; JSON is JavaScript Object Notation; an entry
point is a name a Python package publishes so other programs can find its code; ETag is the
validator a server sends so a client can ask "has this changed?".

## How to read this guide

- Commands and code marked **run here** were run in this repository's container, and the result
  is stated.
- What could not be confirmed says **not verified**.

## The interface

The base class is `SourceAdapter` in
[`rssphaser/sources/adapters/base.py`](../rssphaser/sources/adapters/base.py).

Class attributes:

| Attribute | Meaning |
|---|---|
| `kind` | Short name stored with every source of this type, for example `rss`. Never change it later. |
| `label` | The name people see when they choose a type. |
| `minimum_interval_minutes` | The shortest time between polls, even when the instance interval is shorter. |
| `sample_config` | A valid configuration for `manage.py check_adapters`; `None` skips the adapter there. |
| `polled_without_subscription` | `True` if the source is fetched even when no workspace subscribes, because it feeds instance-wide facts (default `False`; only `cisa_kev` sets it). The scheduler creates the source from `sample_config` while the type is switched on. |
| `supports_discovery` | `True` if the new-source page may look for feeds on a web page typed into the form (default `False`). |

Methods you write:

- `config_form_class()`: a Django form class. People fill it in to add a source.
- `canonical_config(raw)`: takes the form's cleaned data and returns the normalised
  configuration. Raise `ValidationError` for bad input. Two subscriptions with the same
  canonical configuration share **one** source, which is fetched once.
- `display_url(config)`: an address that is safe to show: no credentials, no query string.
- `fetch(source, http)`: fetch once and return a `FetchResult`.

What `fetch` gets and returns:

- `source` has `config`, `etag`, `last_modified` and `cursor` (a dictionary the adapter owns).
- `http` is the safe HTTP client (`SafeHttpClient`). Use `http.get(url, etag=..., last_modified=...,
  headers=...)`. It refuses private and internal addresses, checks every redirect and caps the
  size. HTTP error statuses come back as a result; network failures raise `FetchError`.
- Return `FetchResult("ok", items=[...], state={...}, skipped_items=n)`, `FetchResult("not_modified")`
  or `FetchResult("error", error="...")`. Put network failures **in the result**, not in
  exceptions (`retry_after_seconds` asks for a longer wait).
- `FetchResult` can also carry facts for the priority badges (stored by the pipeline in the same
  transaction as the items):
  - `skipped_items`: records the adapter could not read and left out. Catch
    `UNREADABLE_RECORD_ERRORS` (in `adapters/common.py`, the one tuple of errors a malformed
    record can raise) around each record, count it, and go on; one bad record must not fail the
    poll.
  - `severity_facts`: a list of `SeverityFact(identifier, origin, severity, score)`, with
    `origin` `"nvd"` or `"github"` and `severity` one of `SEVERITIES`.
  - `kev_catalog`: only `cisa_kev` sets it, to the whole catalog as `KevFact(cve_id, added_on,
    ransomware)`. `None` means "no catalog in this result"; the pipeline makes the stored KEV set match
    the list, but holds back removals when the catalog shrinks by too much at once.
- Each item is a `NormalizedItem`: `dedup_id` (stable and unique per source), `title`, `link`,
  `html` (clean it with `sanitize_html`), `text` (plain text, `html_to_text`), and optionally
  `author`, `published`, `identifiers` and `extra`.
- `state`: the keys `etag` and `last_modified` are stored on the source. Every other key is
  merged into the source's `cursor` for the next poll (the pipeline does this in
  `rssphaser/sources/pipeline.py`).
- An unexpected exception is caught by the pipeline, logged, and stored as the fixed text
  "internal error". The source then backs off like any failing source.

Helpers in `rssphaser/sources/content.py`: `sanitize_html`, `html_to_text`, `safe_link`,
`extract_identifiers`. The shipped adapters to copy from are
[`rss.py`](../rssphaser/sources/adapters/rss.py) and
[`github_advisories.py`](../rssphaser/sources/adapters/github_advisories.py).

### Shared helpers and refusal statuses

`adapters/common.py` holds what the adapters share, so no adapter imports another:
`parse_json_body`, `retry_after_seconds`, `RATE_LIMIT_STATUSES` (403 and 429),
`FIRST_POLL_LOOKBACK` (7 days) and `UNREADABLE_RECORD_ERRORS`. The NVD adapter adds
`NVD_REFUSAL_STATUSES` (403, 429 and 503), which it treats as a refusal and waits out (the
server's `Retry-After`, else 10 minutes). Its optional key goes in the `apiKey` header only;
`http.py` lists `apiKey` among the credential headers, so it is dropped on a redirect to
another origin.

## The registry and its entry point group

The registry is [`rssphaser/sources/adapters/__init__.py`](../rssphaser/sources/adapters/__init__.py).

- `register_adapter(adapter)` makes an **instance** available under its `kind`.
- Built-in adapters are registered by one line each at the bottom of that file. To add a
  built-in one, write its module next to `rss.py` and add one `register_adapter(...)` line.
- A separate package registers through the entry point group
  **`rssphaser.source_adapters`**. Each entry point must load to an adapter **instance**, not a
  class.
- Entry points are read **once per process**, the first time adapters are needed. Install the
  package, then restart `web` and `scheduler`.
- An entry point that fails to load is skipped with a warning in the log; the built-in types
  keep working.
- Instance switches: the built-in types have an on/off switch in Instance settings (RSS on,
  GitHub advisories off by default). A kind without a switch, such as one from a package, is
  always enabled. To turn it off, uninstall the package; its existing sources then fail with
  "unknown source type".

## A minimal adapter

This adapter reads a JSON list of entries from one address. It is a teaching example, not a
shipped type. Save it as `json_list_adapter.py`:

```python
"""A source type that reads a JSON list of entries from one address."""

import json
from urllib.parse import urlsplit, urlunsplit

from django import forms
from django.core.exceptions import ValidationError

from rssphaser.core.hashing import sha256_hex
from rssphaser.sources.adapters.base import FetchResult, NormalizedItem, SourceAdapter
from rssphaser.sources.content import html_to_text, safe_link, sanitize_html
from rssphaser.sources.errors import FetchError

NOT_MODIFIED = 304
ERROR_STATUS_START = 400


class JsonListConfigForm(forms.Form):
    url = forms.URLField(label="Address", max_length=2048, assume_scheme="https")


class JsonListAdapter(SourceAdapter):
    kind = "json_list"
    label = "JSON list"
    minimum_interval_minutes = 15
    sample_config = {"url": "https://example.org/entries.json"}

    def config_form_class(self):
        return JsonListConfigForm

    def canonical_config(self, raw: dict) -> dict:
        parts = urlsplit(str(raw.get("url", "")).strip())
        if parts.scheme not in ("http", "https") or not parts.netloc or "@" in parts.netloc:
            raise ValidationError("Enter an http or https address without a user name.")
        return {"url": urlunsplit(parts)}

    def display_url(self, config: dict) -> str:
        return urlunsplit(urlsplit(config["url"])._replace(query=""))

    def fetch(self, source, http) -> FetchResult:
        try:
            result = http.get(
                source.config["url"],
                etag=source.etag or None,
                last_modified=source.last_modified or None,
            )
        except FetchError as error:
            return FetchResult("error", error=str(error))
        if result.status == NOT_MODIFIED:
            return FetchResult("not_modified")
        if result.status >= ERROR_STATUS_START:
            return FetchResult("error", error=f"HTTP {result.status}")
        return _parse(result)


def _parse(result) -> FetchResult:
    try:
        entries = json.loads(result.body)
    except ValueError:
        return FetchResult("error", error="not JSON")
    if not isinstance(entries, list):
        return FetchResult("error", error="not a list")
    items, skipped = [], 0
    for entry in entries:
        try:
            items.append(_item(entry))
        except (KeyError, TypeError, AttributeError):
            skipped += 1  # one bad entry must not fail the whole poll
    state = {
        "etag": result.headers.get("etag", ""),
        "last_modified": result.headers.get("last-modified", ""),
    }
    return FetchResult("ok", items=items, state=state, skipped_items=skipped)


def _item(entry: dict) -> NormalizedItem:
    summary = entry.get("summary", "")
    return NormalizedItem(
        dedup_id=sha256_hex(str(entry["id"])),
        title=entry["title"],
        link=safe_link(entry.get("url", "")),
        html=sanitize_html(summary),
        text=html_to_text(summary),
    )


ADAPTER = JsonListAdapter()
```

Register it from a package with this in the package's `pyproject.toml`:

```toml
[project.entry-points."rssphaser.source_adapters"]
json_list = "json_list_adapter:ADAPTER"
```

**Run here:** a package folder with this module and an `entry_points.txt` in that form was put
on the Python path. `all_adapters()` then listed `json_list` next to `rss` and
`github_advisories`, and `manage.py check_adapters` printed "json_list: sample configuration is
valid".

## Test it with recorded responses

Tests never use the network. Save a real response body as a fixture (remove anything private
from it) and feed it to the adapter through a stand-in for the HTTP client.
`rssphaser/sources/tests/test_rss.py` does the same with `FakeHttp`.

`tests/fixtures/entries.json`:

```json
[
  {"id": "a-1", "title": "Ransomware wave hits hospitals", "url": "https://example.org/a-1", "summary": "<p>A new <b>ransomware</b> family.</p>"},
  {"id": "a-2", "title": "Patch Tuesday", "url": "https://example.org/a-2", "summary": "Fixes for 60 flaws."},
  {"title": "An entry without an id"}
]
```

`tests/test_json_list_adapter.py`:

```python
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError

from rssphaser.sources.http import HttpResult

from json_list_adapter import ADAPTER

FIXTURES = Path(__file__).parent / "fixtures"


class FakeHttp:
    """Stands in for SafeHttpClient: returns one recorded response."""

    def __init__(self, result):
        self.result = result

    def get(self, url, *, etag=None, last_modified=None, headers=None):
        return self.result


class FakeSource:
    config = {"url": "https://example.org/entries.json"}
    etag = ""
    last_modified = ""


def recorded(name, status=200):
    body = (FIXTURES / name).read_bytes()
    return HttpResult(status=status, headers={"etag": '"v1"'}, body=body, final_url="x")


def test_it_reads_the_recorded_entries():
    result = ADAPTER.fetch(FakeSource(), FakeHttp(recorded("entries.json")))
    assert result.status == "ok"
    assert [item.title for item in result.items] == [
        "Ransomware wave hits hospitals",
        "Patch Tuesday",
    ]
    assert result.skipped_items == 1
    assert result.state["etag"] == '"v1"'


def test_an_unchanged_source_is_not_an_error():
    result = ADAPTER.fetch(FakeSource(), FakeHttp(recorded("entries.json", status=304)))
    assert result.status == "not_modified"


def test_an_address_with_a_password_is_refused():
    with pytest.raises(ValidationError):
        ADAPTER.canonical_config({"url": "https://user:secret@example.org/x.json"})
```

**Run here:** this module and these tests (plus one more that registered the adapter and looked
it up with `get_adapter`) were copied into `rssphaser/sources/tests/` and passed (4 tests). The
copies were removed afterwards. Run tests in this repository with
`pytest rssphaser/sources/tests` (see [CONTRIBUTING.md](../CONTRIBUTING.md)).

The live endpoints of the shipped adapters are checked by a separate CI (continuous
integration) workflow, `.github/workflows/live-check.yml`, which can be started by hand and also
runs weekly. The tests do not do it.

### KEV and NVD: field names not verified against the live service

The `cisa_kev` and `nvd` adapters were written from library source (`cisa-kev` 2.0.2, `nvdlib`
0.9.0) and hand-built fixtures, because the services cannot be reached from the build container.
Every KEV and NVD field name, date format and limit in them is **not verified against the live
service** until the first green run of the live-check workflow. The weekly workflow fails when a
record is skipped as unreadable, the KEV catalog yields no entries, NVD returns no items for its
window, or a page is over the size cap. An empty KEV item list alone is only a warning.

Still open ("confirm at build"). A green live check settles these, because the adapter needs
them to read a record at all:

- KEV top-level `count` and `title` (not used by the adapter).
- NVD `cpeMatch[].criteria` inside a CVE record.
- NVD `descriptions[].value`.
- Whether NVD accepts a `Z` date suffix (we send `+00:00`).

A green check does not prove these, because a wrong guess changes behavior without failing a
read. Look for them in a real response when you trim the fixtures:

- KEV conditional requests (ETag and Last-Modified); the adapter works without them.
- KEV `knownRansomwareCampaignUse` values other than `"Known"`.
- NVD date windows of at most 120 days.
- NVD `cpeMatch[].vulnerable`.
- NVD `descriptions[].lang` == `"en"`.
- NVD `vulnStatus` value `"Rejected"`.
- The time zone of NVD `published` and `lastModified` (no offset is read as UTC).
- The size of a 500-result NVD page against the 10 MB client cap. Run the check once without
  the severity filter, which gives the largest page.
- What NVD answers for an invalid or revoked `NVD_API_KEY`.

After the first green run, replace the hand-built fixtures with trimmed real responses.

## Getting a package into the container image

The release image installs only the locked dependencies of RSSPhaser. A package has to be
installed into the same Python environment, so you build your own image on top of ours (or
change `Dockerfile.v2`). **Not run here and not verified.** Restart the containers afterwards.

## Trust: adapters run with full trust

- An adapter is ordinary Python code. `entry_point.load()` imports it into the **same process**
  as the website and the scheduler. It can read the environment (secrets such as `SECRET_KEY`
  and `DB_PASSWORD`), use the database and open its own network connections.
- The safe HTTP client protects only requests that go **through** it. Nothing stops an adapter
  from using another network library.
- Nothing sandboxes an adapter. Install only packages you trust and have read, as you would
  any other code that runs inside the site.
- Anyone who can add a package to the image can add an adapter. People using the site cannot:
  they can only choose among the installed types.
