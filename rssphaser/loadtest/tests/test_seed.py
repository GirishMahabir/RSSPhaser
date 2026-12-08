from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem
from rssphaser.filtering.models import Keyword
from rssphaser.sources.models import Source, Subscription

pytestmark = pytest.mark.django_db

SMALL = ("--users", "2", "--sources", "5", "--items-per-workspace", "30")


def run_seed(*args):
    out = StringIO()
    call_command("seed_load_test", *args, stdout=out)
    return out.getvalue()


def row_counts():
    models = (User, Source, Subscription, Keyword, Article, InboxItem)
    return {model.__name__: model.objects.count() for model in models}


def test_seed_refuses_with_real_users():
    User.objects.create_user("alice")
    before = row_counts()

    with pytest.raises(CommandError, match="alice|other users"):
        run_seed(*SMALL)

    assert row_counts() == before


def test_seed_refuses_the_administrator_unless_allowed():
    User.objects.create_superuser("admin", password="x")  # noqa: S106
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL)
    assert row_counts() == before

    run_seed(*SMALL, "--allow-admin")
    assert User.objects.filter(username__startswith="loadtest-").count() == 2


def test_seed_refuses_when_load_test_data_is_already_there():
    run_seed(*SMALL)
    before = row_counts()

    with pytest.raises(CommandError, match="--remove"):
        run_seed(*SMALL)

    assert row_counts() == before


def test_seed_and_remove_round_trip():
    admin = User.objects.create_superuser("admin", password="x")  # noqa: S106
    before = row_counts()

    run_seed(*SMALL, "--allow-admin")

    users = User.objects.filter(username__startswith="loadtest-")
    assert sorted(users.values_list("username", flat=True)) == ["loadtest-1", "loadtest-2"]
    assert not any(user.has_usable_password() for user in users)
    assert Source.objects.count() == 5
    for user in users:
        workspace = user.personal_workspace
        assert workspace.general_list.keywords.count() == 20
        assert workspace.inbox_items.count() == 30
        assert workspace.subscriptions.count() == 5

    run_seed("--remove")

    assert row_counts() == before
    assert User.objects.get() == admin


def test_remove_keeps_sources_another_subscription_uses():
    run_seed(*SMALL)
    keeper = User.objects.create_user("keeper").personal_workspace
    shared = Source.objects.order_by("id").first()
    Subscription.objects.create(workspace=keeper, source=shared)

    run_seed("--remove")

    assert list(Source.objects.all()) == [shared]
    assert User.objects.filter(username="keeper").exists()


def test_seed_refuses_an_inactive_real_user():
    User.objects.create_superuser("admin", password="x", is_active=False)  # noqa: S106
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL, "--allow-admin")

    assert row_counts() == before


def test_seed_refuses_a_staff_user_who_is_not_a_superuser():
    User.objects.create_user("staffer", is_staff=True)
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL, "--allow-admin")

    assert row_counts() == before


def test_allow_admin_permits_exactly_one_user():
    User.objects.create_superuser("admin", password="x")  # noqa: S106
    User.objects.create_superuser("admin2", password="x")  # noqa: S106
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL, "--allow-admin")

    assert row_counts() == before


def test_allow_admin_does_not_cover_an_administrator_and_another_user():
    User.objects.create_superuser("admin", password="x")  # noqa: S106
    User.objects.create_user("alice")
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL, "--allow-admin")

    assert row_counts() == before


def test_a_loadtest_named_user_with_a_password_is_a_real_user():
    real = User.objects.create_user("loadtest-3", password="secret")  # noqa: S106
    before = row_counts()

    with pytest.raises(CommandError):
        run_seed(*SMALL)
    assert row_counts() == before

    run_seed("--remove")
    assert User.objects.filter(pk=real.pk).exists()


@pytest.mark.parametrize("option", ["--users", "--sources"])
def test_seed_refuses_a_size_of_zero(option):
    args = ["--users", "2", "--sources", "5", "--items-per-workspace", "30"]
    args[args.index(option) + 1] = "0"

    with pytest.raises(CommandError, match=option):
        run_seed(*args)

    assert User.objects.count() == 0


def test_remove_leaves_a_real_source_with_a_lookalike_address():
    run_seed(*SMALL)
    lookalike = Source.objects.create(
        kind="rss",
        config={"url": "https://elsewhere.example/?u=https://feed-1.loadtest.example.org/x"},
        fetch_key="b" * 64,
        display_url="https://elsewhere.example/https://feed-1.loadtest.example.org/x",
    )

    run_seed("--remove")

    assert list(Source.objects.all()) == [lookalike]
