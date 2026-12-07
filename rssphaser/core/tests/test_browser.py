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
