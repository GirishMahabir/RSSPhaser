import os

import pytest

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(
        os.environ.get("RUN_BROWSER_TESTS") != "1", reason="set RUN_BROWSER_TESTS=1"
    ),
]

if os.environ.get("RUN_BROWSER_TESTS") == "1":
    # Playwright's sync API runs an event loop that trips Django's async-safety check.
    os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
    # pytest-django's live_server is session-scoped and starts before any per-test setting could
    # apply, and the suite runs without collectstatic: let WhiteNoise serve straight from the
    # source tree.
    from django.conf import settings

    settings.WHITENOISE_USE_FINDERS = True

VIEWPORTS = [(1280, 800), (390, 844)]


@pytest.fixture
def browser_page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        )
        yield browser
        browser.close()


def _assert_layout(page, width):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # The stylesheet really loaded (browser default body margin is 8px, ours is 0).
    assert page.evaluate("getComputedStyle(document.body).marginTop") == "0px"
    menu_summary = page.locator("details.menu summary")
    if menu_summary.count():
        assert menu_summary.is_visible() == (width < 720)
        assert page.locator(".nav-wide .signout-form button").is_visible() == (width >= 720)


def _check(browser, url, width, height):
    page = browser.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    page.goto(url)
    page.wait_for_load_state("networkidle")
    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_login_page_loads_cleanly(browser_page, live_server, width, height):
    _check(browser_page, f"{live_server.url}/accounts/login/", width, height)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_signed_in_dashboard_loads_cleanly(
    browser_page, live_server, django_user_model, width, height
):
    user = django_user_model.objects.create_user("pat", password="a-long-password-4")
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("input[name=login]", "pat")
    page.fill("input[name=password]", "a-long-password-4")
    page.click("form button[type=submit]")
    page.wait_for_url(f"**/w/{user.personal_workspace.slug}/")
    page.wait_for_load_state("networkidle")
    assert "Getting started" in page.content()
    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


def _sign_in(page, live_server, username):
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("input[name=login]", username)
    page.fill("input[name=password]", "a-long-password-4")
    page.click("form button[type=submit]")
    page.wait_for_load_state("networkidle")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_wordlist_terms_change_in_place(
    browser_page, live_server, django_user_model, width, height
):
    from rssphaser.filtering.models import KeywordList

    user = django_user_model.objects.create_user("quinn", password="a-long-password-4")
    wordlist = KeywordList.objects.create(workspace=user.personal_workspace, name="Linux")
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "quinn")
    page.goto(f"{live_server.url}/w/{user.personal_workspace.slug}/wordlists/{wordlist.pk}/")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.sameDocument = true")

    page.fill("#term-new-term", "exim")
    page.click("button:has-text('Add term')")
    page.wait_for_selector("#terms input[value=exim]")
    page.click("button:has-text('Disable')")
    page.wait_for_selector("#terms .badge:has-text('Off')")

    assert page.evaluate("window.sameDocument") is True  # htmx swapped, the page did not reload
    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_source_pages_load_and_the_test_preview_runs_in_place(
    browser_page, live_server, django_user_model, width, height
):
    from rssphaser.sources.models import Source, Subscription

    user = django_user_model.objects.create_user("rowan", password="a-long-password-4")
    workspace = user.personal_workspace
    source = Source.objects.create(
        kind="rss", config={"url": "https://example.org/f.xml"}, fetch_key="b" * 64
    )
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="Wire")
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "rowan")
    base = f"{live_server.url}/w/{workspace.slug}/sources/"
    for address in (base, f"{base}new/", f"{base}{subscription.pk}/"):
        page.goto(address)
        page.wait_for_load_state("networkidle")
        _assert_layout(page, width)
    page.evaluate("window.sameDocument = true")

    page.click("button:has-text('Run test')")
    page.wait_for_selector("#test-result .result")

    assert page.evaluate("window.sameDocument") is True
    assert not [m for m in messages if "Content Security Policy" in m], messages
    page.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_inbox_dismisses_and_previews_in_place(
    browser_page, live_server, django_user_model, width, height
):
    from rssphaser.articles.models import Article, InboxItem
    from rssphaser.sources.models import Source, Subscription

    user = django_user_model.objects.create_user("sage", password="a-long-password-4")
    workspace = user.personal_workspace
    source = Source.objects.create(
        kind="rss", config={"url": "https://example.org/f.xml"}, fetch_key="c" * 64
    )
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="Wire")
    for name in ("Exim flaw", "Kernel bug"):
        article = Article.objects.create(
            source=source,
            dedup_id=name,
            title=name,
            html=f"<p>{name} details</p>",
            content_hash="d",
        )
        InboxItem.objects.create(
            workspace=workspace, article=article, subscription=subscription, matched_terms=["exim"]
        )
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "sage")
    page.goto(f"{live_server.url}/w/{workspace.slug}/inbox/")
    page.wait_for_load_state("networkidle")
    _assert_layout(page, width)
    page.evaluate("window.sameDocument = true")

    page.click(".item-title a >> nth=0")
    page.wait_for_selector("#preview .article-body")
    assert page.locator("#preview .article-body").inner_text().endswith("details")
    page.click("button[data-action=dismiss] >> nth=0")
    page.wait_for_selector(".item.off button[data-action=undo]")

    page.focus(".item-title a")
    page.keyboard.press("j")
    page.keyboard.press("d")
    page.wait_for_selector(".item.off >> nth=1")

    assert page.evaluate("window.sameDocument") is True  # htmx swapped, the page did not reload
    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_administrator_sets_up_the_second_factor_with_a_clean_csp(
    browser_page, live_server, django_user_model, totp_code, width, height
):
    django_user_model.objects.create_user("tess", password="a-long-password-4", is_staff=True)
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "tess")
    # Sent to the setup page, which asks for the password again first.
    page.fill("input[name=password]", "a-long-password-4")
    page.press("input[name=password]", "Enter")
    page.wait_for_url("**/accounts/2fa/totp/activate/")
    page.wait_for_load_state("networkidle")
    _assert_layout(page, width)
    qr_code = page.locator("img[src^='data:image/svg+xml']")
    assert qr_code.evaluate("img => img.complete && img.naturalWidth > 0")

    page.fill("input[name=code]", totp_code(page.input_value("#authenticator_secret")))
    page.click("button:has-text('Activate')")
    page.wait_for_url("**/accounts/2fa/recovery-codes/")
    page.wait_for_load_state("networkidle")
    assert page.locator("#recovery_codes").input_value().count("\n") == 9
    _assert_layout(page, width)

    page.goto(f"{live_server.url}/admin/")
    assert page.locator("#site-name").count() == 1
    assert not [m for m in messages if "Content Security Policy" in m], messages
    page.close()


@pytest.mark.django_db(transaction=True)
def test_sign_in_with_an_authenticator_code_loads_cleanly(
    browser_page, live_server, django_user_model, totp_for, totp_code
):
    user = django_user_model.objects.create_user("uma", password="a-long-password-4")
    secret = totp_for(user)
    page = browser_page.new_page(viewport={"width": 1280, "height": 800})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "uma")
    page.wait_for_url("**/accounts/2fa/authenticate/")

    page.fill("input[name=code]", totp_code(secret))
    page.press("input[name=code]", "Enter")
    page.wait_for_url(f"**/w/{user.personal_workspace.slug}/")
    assert not [m for m in messages if "Content Security Policy" in m], messages
    page.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_account_settings_pages_load_cleanly(
    browser_page, live_server, django_user_model, width, height
):
    django_user_model.objects.create_user("tess", password="a-long-password-4")
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "tess")
    for path in ("settings/", "settings/profile/", "accounts/email/", "accounts/sessions/"):
        page.goto(f"{live_server.url}/{path}")
        page.wait_for_load_state("networkidle")
        _assert_layout(page, width)
    assert not [m for m in messages if "Content Security Policy" in m], messages
    page.close()


class _FakeLinkClient:
    """Stands in for the safe HTTP client, so the test never opens a network connection."""

    def get(self, url):
        from rssphaser.sources.http import HttpResult

        page = b"<html><head><title>Linked advisory</title></head><body></body></html>"
        return HttpResult(
            status=200, headers={"content-type": "text/html"}, body=page, final_url=url
        )


def _turn_collections_on():
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": True})


def _inbox_with_one_article(workspace):
    from rssphaser.articles.models import Article, InboxItem
    from rssphaser.sources.models import Source, Subscription

    source = Source.objects.create(
        kind="rss", config={"url": "https://example.org/f.xml"}, fetch_key="e" * 64
    )
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="Wire")
    article = Article.objects.create(
        source=source, dedup_id="x", title="Exim flaw", html="<p>Exim details</p>", content_hash="d"
    )
    InboxItem.objects.create(
        workspace=workspace, article=article, subscription=subscription, matched_terms=["exim"]
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_collection_save_and_add_by_link_in_place(
    browser_page, live_server, django_user_model, monkeypatch, width, height
):
    from rssphaser.library.models import Collection

    # The live server runs in a thread of this process, so the replacement applies to it too.
    monkeypatch.setattr("rssphaser.library.by_link.make_client", _FakeLinkClient)
    _turn_collections_on()
    user = django_user_model.objects.create_user("vera", password="a-long-password-4")
    workspace = user.personal_workspace
    collection = Collection.objects.create(workspace=workspace, name="Client A")
    _inbox_with_one_article(workspace)
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "vera")

    page.goto(f"{live_server.url}/w/{workspace.slug}/inbox/")
    page.wait_for_load_state("networkidle")
    page.click(".item-title a >> nth=0")
    page.wait_for_selector("#preview .save-form")
    page.fill("#save-note", "Patch this week")
    page.click("#preview .save-form button[type=submit]")
    page.wait_for_load_state("networkidle")

    page.goto(f"{live_server.url}/w/{workspace.slug}/collections/{collection.pk}/")
    page.wait_for_load_state("networkidle")
    assert page.locator("#items .item-title:has-text('Exim flaw')").count() == 1
    assert "Patch this week" in page.locator("#items .note").inner_text()
    _assert_layout(page, width)

    page.click("#items details:has(summary:has-text('Edit note')) summary")
    page.fill("#items textarea[name=client_note]", "Patch today")
    page.click("button:has-text('Save note')")
    page.wait_for_selector("#items .note:has-text('Patch today')")

    page.click("#items button:has-text('Remove')")
    page.wait_for_selector("#items button:has-text('Undo')")
    assert page.locator("#items .item-title").count() == 0
    page.click("#items button:has-text('Undo')")
    page.wait_for_selector("#items .item-title:has-text('Exim flaw')")

    page.fill("#items input[type=url]", "https://example.org/advisory/2026-0042")
    page.click("button:has-text('Fetch and add')")
    page.wait_for_selector("#items .item-title:has-text('Linked advisory')")

    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


def _collection_with_articles(workspace, titles):
    from rssphaser.articles.models import Article
    from rssphaser.library.models import Collection, SavedArticle
    from rssphaser.sources.models import Source

    collection = Collection.objects.create(workspace=workspace, name="Reading")
    source = Source.objects.create(kind="rss", config={}, fetch_key="f" * 64)
    for title in titles:
        article = Article.objects.create(
            source=source, dedup_id=title, title=title, content_hash="c" * 64
        )
        SavedArticle.objects.create(collection=collection, article=article)


def _create_contact_and_digest(page, base):
    page.goto(f"{base}/digests/contacts/new/")
    page.fill("input[name=name]", "Pat Reader")
    page.fill("input[name=email]", "pat@example.test")
    page.click("main form button[type=submit]")
    page.wait_for_load_state("networkidle")

    page.goto(f"{base}/digests/new/")
    page.fill("input[name=name]", "Weekly news")
    page.check("input[name=collections]")
    page.check("input[name=recipients]")
    page.fill("input[name=subject]", "News for {contact_name}")
    page.click("main form button[type=submit]")
    page.wait_for_load_state("networkidle")


def _item_titles(page):
    return page.locator("#items .item:not(.off) .item-title").all_inner_texts()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_digest_editor_and_draft_review_in_place(
    browser_page, live_server, django_user_model, digests_on, width, height
):
    from rssphaser.digests import runs
    from rssphaser.digests.models import Digest, OutboundEmail

    user = django_user_model.objects.create_user("dora", password="a-long-password-4")
    workspace = user.personal_workspace
    _collection_with_articles(workspace, ["Alpha", "Bravo", "Charlie"])
    base = f"{live_server.url}/w/{workspace.slug}"
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "dora")

    _create_contact_and_digest(page, base)
    digest = Digest.objects.get(workspace=workspace)
    assert digest.recipients.count() == 1
    _assert_layout(page, width)

    run = runs.freeze(digest)
    page.goto(f"{base}/digests/runs/{run.pk}/")
    page.wait_for_load_state("networkidle")
    assert len(_item_titles(page)) == 3
    preview_before = page.get_attribute("#preview-frame", "src")
    _assert_layout(page, width)

    # Untick the first item: the list and the preview change without a page load.
    first = _item_titles(page)[0]
    page.locator("#items .item:not(.off) input[type=checkbox]").first.uncheck()
    page.wait_for_selector("#items .item.off")
    assert first not in _item_titles(page)
    assert page.get_attribute("#preview-frame", "src") != preview_before

    # Reorder: the second item moves up and the list is swapped in place.
    before = _item_titles(page)
    page.locator("#items .item:not(.off) button:has-text('Down')").first.click()
    page.wait_for_function(
        "titles => document.querySelector('#items .item:not(.off) .item-title').textContent"
        " !== titles[0]",
        arg=before,
    )
    assert _item_titles(page)[0] == before[1]

    frame = page.frame_locator("#preview-frame")
    frame.locator("body").wait_for()
    assert before[0] in frame.locator("body").inner_text()
    assert first not in frame.locator("body").inner_text()

    page.click("button:has-text('Approve, send')")
    page.wait_for_load_state("networkidle")
    row = page.locator("tr:has-text('pat@example.test')")
    assert row.locator("td:text-is('Pending')").count() == 1
    assert OutboundEmail.objects.get().status == OutboundEmail.Status.PENDING

    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()


def _turn_m7_switches_on():
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(
        pk=1,
        defaults={
            "collections_enabled": True,
            "adapter_cisa_kev_enabled": True,
            "adapter_nvd_enabled": True,
        },
    )


def _seed_signal_inbox(workspace):
    """An old KEV article, a newer RSS article with the same CVE, and the newest critical one."""
    from datetime import timedelta

    from django.utils import timezone

    from rssphaser.articles.models import Article, InboxItem, VulnerabilityInfo
    from rssphaser.articles.priority import bonuses_for
    from rssphaser.sources.models import Source, Subscription

    VulnerabilityInfo.objects.create(identifier="CVE-2026-1111", kev_added_on=timezone.now().date())
    VulnerabilityInfo.objects.create(identifier="CVE-2026-2222", nvd_severity="critical")
    rows = [  # title, source kind, CVE, hours ago
        ("Exploited in the wild", "cisa_kev", "CVE-2026-1111", 5),
        ("Exim flaw reported", "rss", "CVE-2026-1111", 3),
        ("Kernel overflow", "rss", "CVE-2026-2222", 1),
    ]
    bonuses = bonuses_for({title: [cve] for title, _kind, cve, _hours in rows})
    for number, (title, kind, cve, hours) in enumerate(rows):
        source = Source.objects.create(kind=kind, config={}, fetch_key=f"{number}" * 64)
        subscription = Subscription.objects.create(
            workspace=workspace, source=source, label=f"Source {number}"
        )
        article = Article.objects.create(
            source=source,
            dedup_id=title,
            title=title,
            content_hash="d" * 64,
            identifiers=[cve],
            signal_bonus=bonuses[title],
        )
        InboxItem.objects.create(
            workspace=workspace,
            article=article,
            subscription=subscription,
            matched_at=timezone.now() - timedelta(hours=hours),
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_inbox_badges_priority_and_collection_feed_in_place(
    browser_page, live_server, django_user_model, width, height
):
    from rssphaser.library.models import Collection

    _turn_m7_switches_on()
    user = django_user_model.objects.create_user("nora", password="a-long-password-4")
    workspace = user.personal_workspace
    collection = Collection.objects.create(workspace=workspace, name="Client B")
    _seed_signal_inbox(workspace)
    page = browser_page.new_page(viewport={"width": width, "height": height})
    messages = []
    page.on("console", lambda m: messages.append(m.text))
    _sign_in(page, live_server, "nora")

    inbox = f"{live_server.url}/w/{workspace.slug}/inbox/"
    page.goto(inbox)
    page.wait_for_load_state("networkidle")
    assert page.locator(".item .badge:has-text('Actively exploited')").count() == 2
    assert page.locator(".item .badge:has-text('Critical')").count() == 1
    assert page.locator(".item .chip.related:has-text('Also reported by 1 source')").count() == 2
    assert (
        page.locator(".item-title").first.inner_text().strip() == "Kernel overflow"
    )  # newest first
    _assert_layout(page, width)

    page.select_option("select[name=order]", "priority")
    page.click(".filters button[type=submit]")
    page.wait_for_load_state("networkidle")
    assert page.locator(".item-title").first.inner_text().strip() == "Exim flaw reported"
    assert page.locator(".item").first.locator(".badge:has-text('Actively exploited')").count() == 1

    page.goto(f"{live_server.url}/w/{workspace.slug}/collections/{collection.pk}/")
    page.wait_for_load_state("networkidle")
    page.fill("#feeds input[name=label]", "Client reader")
    page.click("#feeds button:has-text('Create link')")
    page.wait_for_selector("#feeds code")
    assert page.locator("#feeds code").inner_text().endswith("/rss.xml")
    _assert_layout(page, width)
    page.reload()
    page.wait_for_load_state("networkidle")
    assert page.locator("#feeds code").count() == 0  # the address is shown once
    assert page.locator("#feeds td:has-text('Client reader')").count() == 1

    assert not [m for m in messages if "Content Security Policy" in m], messages
    _assert_layout(page, width)
    page.close()
