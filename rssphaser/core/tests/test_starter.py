import io
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.core import starter
from rssphaser.filtering.services import ensure_general_list
from rssphaser.sources.models import Subscription

V1_CONFIG = Path(__file__).resolve().parents[3] / "config.yaml"


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


def test_the_pack_matches_v1_config_yaml():
    pack = starter.load_starter_pack(str(V1_CONFIG))
    assert len(pack.sources) == 5
    assert len(pack.keywords) == 6
    assert pack.sources[0].name == "The Hacker News"
    assert pack.sources[0].url == "https://feeds.feedburner.com/TheHackersNews"
    assert [(k.term, k.mode) for k in pack.keywords][3] == ("CVE-", "contains")


def test_apply_subscribes_and_adds_terms_to_the_general_list(workspace):
    pack = starter.load_starter_pack(str(V1_CONFIG))
    assert starter.apply_starter_pack(workspace, pack) == (5, 6)
    assert Subscription.objects.filter(workspace=workspace).count() == 5
    general = ensure_general_list(workspace)
    terms = {(k.term, k.mode) for k in general.keywords.all()}
    assert ("CVE-", "contains") in terms
    assert ("ransomware", "word") in terms


def test_apply_twice_adds_nothing_the_second_time(workspace):
    pack = starter.load_starter_pack(str(V1_CONFIG))
    starter.apply_starter_pack(workspace, pack)
    assert starter.apply_starter_pack(workspace, pack) == (0, 0)
    assert Subscription.objects.filter(workspace=workspace).count() == 5
    assert ensure_general_list(workspace).keywords.count() == 6


def test_disabled_entries_are_skipped(workspace, tmp_path):
    config = tmp_path / "pack.yaml"
    config.write_text(
        "sources:\n"
        "  - {name: On, url: 'https://a.example/f', enabled: true}\n"
        "  - {name: Off, url: 'https://b.example/f', enabled: false}\n"
        "keywords:\n"
        "  - {term: kept, mode: word, enabled: true}\n"
        "  - {term: dropped, mode: word, enabled: false}\n"
    )
    pack = starter.load_starter_pack(str(config))
    assert starter.apply_starter_pack(workspace, pack) == (1, 1)


def test_the_command_prints_both_counts(workspace):
    out = io.StringIO()
    call_command("seed_starter_pack", workspace=workspace.slug, config=str(V1_CONFIG), stdout=out)
    assert "5" in out.getvalue() and "6" in out.getvalue()
    assert Subscription.objects.filter(workspace=workspace).count() == 5


def test_the_command_rejects_an_unknown_workspace(db):
    with pytest.raises(CommandError):
        call_command("seed_starter_pack", workspace="nope", config=str(V1_CONFIG))


def test_dashboard_offers_the_starter_pack_only_while_there_are_no_sources(
    client, user, workspace, settings
):
    client.force_login(user)
    url = reverse("starter_pack_apply", kwargs={"slug": workspace.slug})
    dashboard = f"/w/{workspace.slug}/"
    assert "Add starter sources" in client.get(dashboard).content.decode()
    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 302
    assert Subscription.objects.filter(workspace=workspace).count() == 5
    assert "Add starter sources" not in client.get(dashboard).content.decode()


def test_the_starter_button_does_nothing_once_there_are_sources(client, user, workspace):
    client.force_login(user)
    url = reverse("starter_pack_apply", kwargs={"slug": workspace.slug})
    client.post(url)
    client.post(url)
    assert Subscription.objects.filter(workspace=workspace).count() == 5


def test_the_starter_button_is_closed_to_outsiders(client, workspace):
    client.force_login(User.objects.create_user("mallory"))
    url = reverse("starter_pack_apply", kwargs={"slug": workspace.slug})
    assert client.post(url).status_code == 404


def test_dashboard_shows_live_counts(client, user, workspace):
    client.force_login(user)
    client.post(reverse("starter_pack_apply", kwargs={"slug": workspace.slug}))
    counts = client.get(f"/w/{workspace.slug}/").context["counts"]
    assert counts.sources == 5
    assert counts.terms == 6
    assert counts.feed_links == 0
    assert counts.unread == 0
