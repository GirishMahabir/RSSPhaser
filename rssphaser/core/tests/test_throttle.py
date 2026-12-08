from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.core import throttle
from rssphaser.core.models import ThrottleCounter
from rssphaser.filtering.models import KeywordList
from rssphaser.sources.retention import prune

HTMX = {"HTTP_HX_REQUEST": "true"}


def test_allow_counts_per_key_and_window(db):
    window = 600
    start = 1_000_000 * window  # the first second of a window
    kwargs = {"limit": 2, "window_seconds": window}

    assert throttle.allow("t", "a", now=start, **kwargs)
    assert throttle.allow("t", "a", now=start + 5, **kwargs)
    assert not throttle.allow("t", "a", now=start + 6, **kwargs)
    assert throttle.allow("t", "b", now=start + 6, **kwargs)  # another key has its own count
    assert throttle.allow("other", "a", now=start + 6, **kwargs)  # so has another scope
    assert throttle.allow("t", "a", now=start + window, **kwargs)  # the next window starts afresh


def test_caller_key_is_the_user_or_the_client_address():
    factory = RequestFactory()
    anonymous = factory.get("/", REMOTE_ADDR="203.0.113.9")
    anonymous.user = AnonymousUser()
    signed_in = factory.get("/", REMOTE_ADDR="203.0.113.9")
    signed_in.user = User(pk=7)

    assert throttle.caller_key(anonymous) == "ip:203.0.113.9"
    assert throttle.caller_key(signed_in) == "user:7"


@pytest.fixture
def wordlist(db):
    alice = User.objects.create_user("alice")
    return KeywordList.objects.create(workspace=alice.personal_workspace, name="Linux")


def preview_url(wordlist):
    return reverse("wordlist_test", args=[wordlist.workspace.slug, wordlist.pk])


def use_up_previews(client, wordlist):
    for _ in range(throttle.PREVIEW.limit):
        assert client.get(preview_url(wordlist)).status_code == 200


def test_preview_throttled_after_limit(client, wordlist):
    client.force_login(User.objects.get(username="alice"))
    use_up_previews(client, wordlist)

    response = client.get(preview_url(wordlist))

    assert response.status_code == 429
    assert 0 < int(response["Retry-After"]) <= throttle.PREVIEW.window_seconds


def test_another_user_is_not_throttled(client, wordlist):
    client.force_login(User.objects.get(username="alice"))
    use_up_previews(client, wordlist)
    bob = User.objects.create_user("bob")
    other = KeywordList.objects.create(workspace=bob.personal_workspace, name="Mine")
    client.force_login(bob)

    assert client.get(preview_url(other)).status_code == 200


def test_throttled_htmx_request_gets_the_message_as_a_fragment(client, wordlist):
    client.force_login(User.objects.get(username="alice"))
    use_up_previews(client, wordlist)

    response = client.get(preview_url(wordlist), **HTMX)

    assert response.status_code == 429
    assert b"Too many requests" in response.content
    assert b"<html" not in response.content


def test_failed_sign_ins_limited(client, db):
    User.objects.create_user("alice", password="long-test-password-1")
    attempt = {"login": "alice", "password": "wrong-password-123"}

    for _ in range(5):
        client.post(reverse("account_login"), attempt)
    response = client.post(
        reverse("account_login"), {"login": "alice", "password": "long-test-password-1"}
    )

    assert b"Too many failed login attempts" in response.content
    assert "_auth_user_id" not in client.session


def test_account_rate_limits_keep_allauth_defaults_for_other_actions():
    limits = settings.ACCOUNT_RATE_LIMITS

    assert limits["login_failed"] == "10/m/ip,5/5m/key"
    assert limits["reset_password"] == "20/m/ip,5/m/key"
    assert limits.keys() == {"login_failed", "reset_password"}  # allauth merges the rest in


def test_429_page_has_no_inline_script_or_style(client, wordlist):
    client.force_login(User.objects.get(username="alice"))
    use_up_previews(client, wordlist)

    html = client.get(preview_url(wordlist)).content.decode()

    assert "Too many requests" in html
    assert "<style" not in html
    assert " style=" not in html
    assert "<script>" not in html
    assert "onclick" not in html


def test_throttled_takes_a_limit_and_answers_429_when_it_is_used_up(db):
    rule = throttle.Limit("decorated", 1, 3600)

    @throttle.throttled(rule)
    def view(request):
        return HttpResponse("ok")

    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    request.htmx = False

    assert view(request).status_code == 200
    assert view(request).status_code == 429


def test_a_long_window_keeps_counting_beyond_five_minutes(db):
    window = 3600
    start = 1_000_000 * window
    kwargs = {"limit": 2, "window_seconds": window}

    assert throttle.allow("t", "a", now=start, **kwargs)
    assert throttle.allow("t", "a", now=start + 600, **kwargs)  # 10 minutes in
    assert not throttle.allow("t", "a", now=start + 1200, **kwargs)


def test_losing_the_race_to_create_the_counter_does_not_raise(db, monkeypatch):
    window_start = 1_000_000 * 600
    ThrottleCounter.objects.create(key="t:a", window_start=window_start, count=1)
    real_increment = throttle._increment
    calls = []

    def misses_the_row_once(counters):
        # As if another worker created the row right after this one looked for it.
        calls.append(1)
        return 0 if len(calls) == 1 else real_increment(counters)

    monkeypatch.setattr(throttle, "_increment", misses_the_row_once)

    assert throttle.allow("t", "a", now=window_start, limit=5, window_seconds=600)
    assert ThrottleCounter.objects.get().count == 2


def test_prune_removes_counters_of_past_windows(db):
    now = 1_000_000 * 3600 + 10
    ThrottleCounter.objects.create(key="t:old", window_start=now - 7200)
    kept = ThrottleCounter.objects.create(key="t:current", window_start=now - 10)

    counts = prune(now=timezone.make_aware(datetime.fromtimestamp(now)))

    assert list(ThrottleCounter.objects.all()) == [kept]
    assert counts["throttle_counters"] == 1
