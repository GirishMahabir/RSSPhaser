"""The personal data export: what it holds, what it never holds, and the download."""

import json

import pytest
from allauth.mfa.models import Authenticator
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.export import export_user_data
from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry
from rssphaser.digests import contacts as contact_services
from rssphaser.digests.models import Digest, DigestRecipient, DigestRun, OutboundEmail
from rssphaser.digests.services import schedule_words
from rssphaser.feeds.models import FeedLink
from rssphaser.feeds.services import create_feed_link
from rssphaser.filtering.models import Keyword
from rssphaser.filtering.services import create_list
from rssphaser.library.items import add_comment, remove, save_article
from rssphaser.library.models import Collection, CollectionShare
from rssphaser.sources.models import Source, Subscription

PASSWORD = "a-long-test-password-1"
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # noqa: S105  (a fixture value)
QUERY_BOUND = 16  # measured 16; fixed however many workspaces, lists and subscriptions exist


@pytest.fixture
def mia(db):
    return User.objects.create_user("mia", "mia@example.org", PASSWORD, display_name="Mia")


def subscribe(workspace, label, key, *, lists=()):
    source = Source.objects.create(
        kind="rss", config={}, fetch_key=key * 64, display_url=f"https://example.org/{key}"
    )
    subscription = Subscription.objects.create(workspace=workspace, source=source, label=label)
    subscription.keyword_lists.set(lists)
    return subscription


def add_inbox_item(workspace, subscription):
    article = Article.objects.create(
        source=subscription.source, title="T", content_hash="h", canonical_url_hash="c"
    )
    return InboxItem.objects.create(workspace=workspace, article=article, subscription=subscription)


@pytest.fixture
def filled(mia):
    workspace = ensure_personal_workspace(mia)
    wordlist = create_list(workspace, "Security")
    Keyword.objects.create(keyword_list=wordlist, term="cve", weight=3)
    subscription = subscribe(workspace, "Wire", "a", lists=[wordlist])
    add_inbox_item(workspace, subscription)
    return workspace


def test_export_contains_own_data_only(mia, filled):
    other = User.objects.create_user("zed", "zed@example.org", PASSWORD)
    stranger = ensure_personal_workspace(other)
    subscribe(stranger, "Secret feed", "b")

    data = export_user_data(mia)

    assert data["format"] == "rssphaser-export" and data["version"] == 3
    assert data["account"]["username"] == "mia"
    assert [w["slug"] for w in data["workspaces"]] == [filled.slug]
    exported = data["workspaces"][0]
    assert exported["role"] == "owner"
    assert exported["inbox_item_count"] == 1
    assert [s["label"] for s in exported["subscriptions"]] == ["Wire"]
    assert exported["subscriptions"][0]["wordlists"] == ["Security"]
    security = next(w for w in exported["wordlists"] if w["name"] == "Security")
    assert security["terms"][0] == {
        "term": "cve",
        "mode": "word",
        "kind": "include",
        "weight": 3,
        "enabled": True,
    }
    assert "zed" not in json.dumps(data) and "Secret feed" not in json.dumps(data)


def _digest_with_recipient(workspace, name="Weekly"):
    contact = contact_services.create_contact(
        workspace, name="Pat", email="pat@example.test", organization="Acme"
    )
    collection = Collection.objects.create(workspace=workspace, name="Reading")
    digest = Digest.objects.create(
        workspace=workspace, name=name, subject="News", intro="Hello", mode="automatic"
    )
    digest.collections.set([collection])
    recipient = DigestRecipient.objects.create(digest=digest, contact=contact)
    return digest, recipient


def test_export_includes_contacts_and_digests_of_own_workspaces_only(mia, filled):
    digest, recipient = _digest_with_recipient(filled)
    DigestRecipient.objects.filter(pk=recipient.pk).update(unsubscribed_at=timezone.now())
    run = DigestRun.objects.create(digest=digest, window_end=timezone.now())
    OutboundEmail.objects.create(run=run, recipient=recipient, email="pat@example.test")
    other = User.objects.create_user("zed", "zed@example.org", PASSWORD)
    _digest_with_recipient(ensure_personal_workspace(other), name="Secret digest")

    exported = export_user_data(mia)["workspaces"][0]

    assert exported["contacts"] == [
        {"name": "Pat", "email": "pat@example.test", "organization": "Acme"}
    ]
    [exported_digest] = exported["digests"]
    assert exported_digest["name"] == "Weekly"
    assert exported_digest["mode"] == "automatic"
    assert exported_digest["subject"] == "News" and exported_digest["intro"] == "Hello"
    assert exported_digest["schedule"] == schedule_words(digest)
    assert exported_digest["collections"] == ["Reading"]
    assert exported_digest["run_count"] == 1
    [entry] = exported_digest["recipients"]
    assert entry["email"] == "pat@example.test" and entry["unsubscribed"] is True
    assert entry["unsubscribed_at"]
    text = json.dumps(export_user_data(mia))
    assert "Secret digest" not in text and "outbound" not in text.lower()


def test_export_leaves_out_contacts_and_digests_of_workspaces_one_only_belongs_to(mia):
    team = Workspace.objects.create(kind=Workspace.Kind.TEAM, name="Team", slug="team")
    WorkspaceMember.objects.create(workspace=team, user=mia, role=WorkspaceMember.Role.MEMBER)
    _digest_with_recipient(team)

    exported = next(w for w in export_user_data(mia)["workspaces"] if w["slug"] == "team")

    assert exported["contacts"] == [] and exported["digests"] == []


def test_export_includes_shared_workspaces_with_the_members_role(mia):
    team = Workspace.objects.create(kind=Workspace.Kind.TEAM, name="Team", slug="team")
    WorkspaceMember.objects.create(workspace=team, user=mia, role=WorkspaceMember.Role.MEMBER)
    roles = {w["slug"]: w["role"] for w in export_user_data(mia)["workspaces"]}
    assert roles["team"] == "member" and roles["mia"] == "owner"


def test_export_never_contains_secrets(mia, filled):
    _, token = create_feed_link(mia, filled, "Reader")
    token_hash = FeedLink.objects.get().token_hash
    Authenticator.objects.create(
        user=mia, type=Authenticator.Type.TOTP, data={"secret": TOTP_SECRET}
    )
    Authenticator.objects.create(
        user=mia, type=Authenticator.Type.RECOVERY_CODES, data={"codes": ["abcd1234"]}
    )

    text = json.dumps(export_user_data(mia))

    for secret in (token, token_hash, mia.password, TOTP_SECRET, "abcd1234", "sessionid"):
        assert secret not in text
    link = json.loads(text)["feed_links"][0]
    assert link["label"] == "Reader" and link["workspace"] == filled.slug
    assert set(link) == {"label", "workspace", "created_at", "last_used_at", "revoked_at"}


def test_export_download_headers_and_audit(client, mia, filled):
    client.force_login(mia)
    response = client.get(reverse("export_data"))

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert response["Content-Disposition"] == 'attachment; filename="rssphaser-export-mia.json"'
    assert json.loads(response.content)["account"]["username"] == "mia"
    entry = AuditEntry.objects.get(action=AuditAction.DATA_EXPORTED)
    assert entry.actor == mia


def test_export_needs_sign_in_and_is_throttled(client, mia):
    assert client.get(reverse("export_data")).status_code == 302
    client.force_login(mia)
    statuses = [client.get(reverse("export_data")).status_code for _ in range(6)]
    assert statuses == [200] * 5 + [429]


def test_settings_hub_links_to_the_export(client, mia):
    client.force_login(mia)
    page = client.get(reverse("account_settings")).content.decode()
    assert f'href="{reverse("export_data")}"' in page


def test_export_uses_a_bounded_number_of_queries(mia, filled):
    for n in range(4):
        workspace = Workspace.objects.create(kind=Workspace.Kind.TEAM, name=f"T{n}", slug=f"t{n}")
        WorkspaceMember.objects.create(
            workspace=workspace, user=mia, role=WorkspaceMember.Role.ADMIN
        )
        _digest_with_recipient(workspace)
        wordlist = create_list(workspace, "L")
        Keyword.objects.create(keyword_list=wordlist, term="x")
        subscribe(workspace, "S", str(n), lists=[wordlist])
    with CaptureQueriesContext(connection) as queries:
        export_user_data(mia)
    assert len(queries) <= QUERY_BOUND


def test_workspaces_are_ordered_in_python_by_name_then_slug(mia):
    # Python puts capitals first; a case-insensitive collation would not.
    for name, slug in (("banana", "b2"), ("Cherry", "c"), ("apple", "a"), ("banana", "b1")):
        workspace = Workspace.objects.create(kind=Workspace.Kind.TEAM, name=name, slug=slug)
        WorkspaceMember.objects.create(workspace=workspace, user=mia)
    slugs = [w["slug"] for w in export_user_data(mia)["workspaces"]]
    assert slugs == ["c", "mia", "a", "b1", "b2"]


def test_terms_and_subscriptions_have_a_fully_determined_order(mia, filled):
    wordlist = filled.keyword_lists.get(name="Security")
    Keyword.objects.create(keyword_list=wordlist, term="cve", mode="contains")
    Keyword.objects.create(keyword_list=wordlist, term="Apt")
    subscribe(filled, "Wire", "c")
    subscribe(filled, "Alpha", "d")
    exported = export_user_data(mia)["workspaces"][0]
    security = next(w for w in exported["wordlists"] if w["name"] == "Security")
    assert [(t["term"], t["mode"]) for t in security["terms"]] == [
        ("Apt", "word"),
        ("cve", "contains"),
        ("cve", "word"),
    ]
    assert [s["label"] for s in exported["subscriptions"]] == ["Alpha", "Wire", "Wire"]


def test_export_leaves_out_other_members_of_a_shared_workspace(mia):
    colleague = User.objects.create_user("colin", "colin@example.org", PASSWORD)
    team = Workspace.objects.create(kind=Workspace.Kind.TEAM, name="Team", slug="team")
    WorkspaceMember.objects.create(workspace=team, user=mia)
    WorkspaceMember.objects.create(workspace=team, user=colleague)
    text = json.dumps(export_user_data(mia))
    assert "colin" not in text and "colin@example.org" not in text


def test_download_filename_survives_a_non_ascii_username(client, db):
    user = User.objects.create_user("zoë", "zoe@example.org", PASSWORD)
    client.force_login(user)
    response = client.get(reverse("export_data"))
    assert response["Content-Disposition"] == (
        "attachment; filename*=utf-8''rssphaser-export-zo%C3%AB.json"
    )


def test_download_is_never_cached(client, mia):
    client.force_login(mia)
    assert "no-store" in client.get(reverse("export_data"))["Cache-Control"]


def _saved_collection(workspace, user, *, title="Exim flaw", name="Client A"):
    collection = Collection.objects.create(workspace=workspace, name=name, description="For A")
    article = Article.objects.create(
        source=Source.objects.create(kind="rss", config={}, fetch_key=title[:1] * 64),
        title=title,
        link=f"https://example.org/{title[:1]}",
        content_hash="h",
        canonical_url_hash=title[:1],
    )
    saved, _ = save_article(
        collection, article, via="manual", added_by=user, client_note="Patch now"
    )
    return collection, saved


def test_export_includes_collections_without_other_users_details(mia, filled):
    colleague = User.objects.create_user("colin", "colin@example.org", PASSWORD)
    collection, saved = _saved_collection(filled, mia)
    CollectionShare.objects.create(collection=collection, user=colleague, role="viewer")
    add_comment(saved, mia, "My own remark")
    add_comment(saved, colleague, "Colin's remark")
    owner = User.objects.create_user("olga", "olga@example.org", PASSWORD)
    other, _ = _saved_collection(
        ensure_personal_workspace(owner), owner, title="Other", name="Hers"
    )
    CollectionShare.objects.create(collection=other, user=mia, role="editor")

    data = export_user_data(mia)

    exported = data["workspaces"][0]["collections"][0]
    assert exported["name"] == "Client A" and exported["description"] == "For A"
    assert exported["share_count"] == 1
    item = exported["items"][0]
    assert item["title"] == "Exim flaw" and item["link"] == "https://example.org/E"
    assert item["client_note"] == "Patch now" and item["via"] == "manual"
    assert [c["text"] for c in item["my_comments"]] == ["My own remark"]
    assert data["shared_with_me"] == [{"collection": "Hers", "role": "editor"}]
    text = json.dumps(data)
    for hidden in ("colin", "colin@example.org", "Colin's remark", "olga", "Other"):
        assert hidden not in text


def test_export_leaves_out_removed_saved_articles(mia, filled):
    _, saved = _saved_collection(filled, mia)
    remove(saved)
    exported = export_user_data(mia)["workspaces"][0]["collections"][0]
    assert exported["items"] == []


def test_export_does_not_load_the_text_of_saved_articles(mia, filled):
    _saved_collection(filled, mia)

    with CaptureQueriesContext(connection) as queries:
        exported = export_user_data(mia)["workspaces"][0]["collections"][0]

    unquoted = [query["sql"].replace('"', "").replace("`", "") for query in queries]
    saved_queries = [sql for sql in unquoted if "library_savedarticle" in sql]
    assert exported["items"][0]["title"] == "Exim flaw"
    assert saved_queries
    assert not [sql for sql in saved_queries if "articles_article.html" in sql]
