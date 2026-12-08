from datetime import UTC, datetime

import pytest
from django.conf import settings
from django.core import mail
from django.core.exceptions import ImproperlyConfigured

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core.env import Env, mailers_config
from rssphaser.digests import message, runs, services
from rssphaser.digests.models import Contact, Digest, DigestRecipient, DigestRunItem
from rssphaser.library.models import Collection, Comment, SavedArticle
from rssphaser.sources.models import Source

# After every row the tests create: added_at is the real time of saving.
NOW = datetime(2100, 1, 1, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    workspace = owner.personal_workspace
    workspace.brand_name = "Acme Reports"
    workspace.accent_color = "#112233"
    workspace.email_footer = "Acme, 1 Example Street"
    workspace.save()
    return workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def digest(workspace, collection, owner):
    contact = Contact.objects.create(workspace=workspace, name="Reader", email="r@example.test")
    return services.save_digest(
        workspace,
        name="Weekly",
        collections=[collection],
        recipients=[contact],
        schedule="weekly",
        send_time=datetime(2026, 1, 1, 8).time(),
        weekday=0,
        day_of_month=1,
        time_zone="Europe/Paris",
        mode="review",
        subject="News for {contact_name}",
        intro="Hello {contact_name}, {count} items in {period}.",
        include_summaries=False,
        reply_to=owner,
    )


def save(collection, key="one", *, text="", link="https://example.test/a", **fields):
    source = Source.objects.get_or_create(kind="rss", config={}, fetch_key="a" * 64)[0]
    article = Article.objects.create(
        source=source,
        dedup_id=key,
        title=fields.pop("title", key),
        link=link,
        text=text,
        published_at=datetime(2026, 12, 6, 23, 30, tzinfo=UTC),
        content_hash="b" * 64,
    )
    return SavedArticle.objects.create(collection=collection, article=article, **fields)


def build(digest, **changes):
    arguments = {
        "intro": digest.intro,
        "subject": digest.subject,
        "recipient_name": "Sam",
        "unsubscribe_url": "https://example.test/u/token/",
        "period": "1 Dec – 8 Dec 2026",
    }
    arguments.update(changes)
    return message.build(digest, message.preview_items(digest, NOW), **arguments)


def test_message_has_text_and_html_with_grouped_items(workspace, collection, digest):
    other = Collection.objects.create(workspace=workspace, name="Watching")
    digest.collections.add(other)
    save(collection, "first", title="First story", source_label="Example News", client_note="Read")
    save(other, "second", title="Second story", position=1)
    save(collection, "third", title="Third story", position=2)

    msg = build(digest)

    assert msg.subject == "News for Sam"
    for body in (msg.text, msg.html):
        assert "Hello Sam, 3 items in 1 Dec – 8 Dec 2026." in body
        assert "First story" in body
        assert body.index("Third story") < body.index("Second story")
    assert "Example News · 7 Dec 2026" in msg.html  # 23:30 UTC is the next day in Paris
    assert "Reading" in msg.html
    assert "Watching" in msg.text
    assert 'href="https://example.test/a"' in msg.html
    assert "https://example.test/a" in msg.text
    assert "Read" in msg.html
    assert "Acme, 1 Example Street" in msg.html
    assert "#112233" in msg.html
    assert 'alt="Acme Reports"' not in msg.html  # no logo uploaded: the brand is text
    assert msg.html.rstrip().endswith("</html>")
    assert msg.html.index("Acme, 1 Example Street") < msg.html.index("/u/token/")
    assert msg.text.rstrip().endswith("https://example.test/u/token/")


def test_logo_is_shown_with_the_brand_as_alt_text(workspace, collection, digest):
    from rssphaser.accounts import branding

    branding.set_logo(workspace, b"\x89PNG\r\n\x1a\nbody", "image/png")
    digest.refresh_from_db()

    msg = build(digest)

    assert 'alt="Acme Reports"' in msg.html
    assert branding.logo_url(workspace) in msg.html


def test_placeholders_replaced_and_braces_otherwise_kept(collection, digest):
    save(collection)

    msg = build(
        digest,
        intro="{0.__class__} {contact_name} {digest} {count}",
        subject="{period} {contact_name} {{count}}",
        recipient_name="{period}",
    )

    assert "{0.__class__} {period} {digest} 1" in msg.text
    assert msg.subject == "1 Dec – 8 Dec 2026 {period} {1}"  # a value is not replaced again


def test_comments_never_in_message(collection, digest, owner):
    saved = save(collection, client_note="Visible note")
    Comment.objects.create(
        saved_article=saved, author=owner, author_label="alice", text="Internal secret remark"
    )

    msg = build(digest)

    assert "Visible note" in msg.text
    for body in (msg.text, msg.html):
        assert "Internal secret remark" not in body


def test_summary_only_when_enabled_and_plain_text_capped(collection, digest):
    save(collection, text="<b>x</b> " + "word " * 200)

    without = build(digest)
    digest.include_summaries = True
    digest.save()
    with_summary = build(digest)

    assert "word word" not in without.text
    assert "word word" in with_summary.text
    summary = [line for line in with_summary.text.splitlines() if "word word" in line][0].strip()
    assert len(summary) == runs.SUMMARY_LENGTH
    assert "<b>" not in with_summary.html  # escaped, never markup
    assert "&lt;b&gt;x&lt;/b&gt;" in with_summary.html


def test_summary_follows_the_digest_option_set_after_the_draft_was_frozen(collection, digest):
    save(collection, text="word " * 100)
    run = runs.freeze(digest, now=NOW)
    assert run.items.get().summary  # always stored; the message decides

    def text_now():
        built = message.build(
            digest,
            run.items.all(),
            intro="",
            subject="s",
            recipient_name="Sam",
            unsubscribe_url="https://example.test/u/token/",
            period="p",
        )
        return built.text

    assert "word word" not in text_now()
    digest.include_summaries = True
    assert "word word" in text_now()


def test_hostile_title_and_javascript_link_neutralised(collection, digest):
    save(collection, "evil", title="<script>alert(1)</script>", link="javascript:alert(1)")

    msg = build(digest)

    assert "<script>" not in msg.html
    assert "&lt;script&gt;" in msg.html
    assert "javascript:" not in msg.html
    assert "javascript:" not in msg.text


def test_from_reply_to_and_list_unsubscribe_headers(collection, digest, owner):
    msg = build(digest)

    assert msg.from_email == f"Acme Reports via RSSPhaser <{settings.DEFAULT_FROM_EMAIL}>"
    assert msg.reply_to == ["alice@example.test"]
    assert msg.headers == {
        "List-Unsubscribe": "<https://example.test/u/token/>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    assert build(digest, unsubscribe_url=None).headers == {}
    owner.is_active = False
    owner.save()
    digest.refresh_from_db()
    assert build(digest).reply_to == []


def test_send_message_uses_digests_mailer_without_prefix(collection, digest):
    msg = build(digest)

    assert message.send_message(msg, to="reader@example.test") is True

    sent = mail.outbox[0]
    assert sent.subject == "News for Sam"
    assert sent.to == ["reader@example.test"]
    assert sent.from_email == msg.from_email
    assert sent.reply_to == msg.reply_to
    assert sent.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert sent.alternatives[0].content == msg.html


def test_snapshot_skips_removed_foreign_and_out_of_window(workspace, collection, digest):
    stranger = User.objects.create_user("eve")
    foreign = Collection.objects.create(workspace=stranger.personal_workspace, name="Theirs")
    digest.collections.add(foreign)
    save(collection, "kept")
    save(collection, "removed", removed_at=NOW)
    save(foreign, "foreign")

    items = runs.snapshot_items(digest, None, NOW).items

    assert [item.title for item in items] == ["kept"]
    assert runs.snapshot_items(digest, NOW, NOW).items == []
    assert all(isinstance(item, DigestRunItem) and item.pk is None for item in items)


def test_digests_mailer_alias_falls_back_to_default_settings():
    base = {
        "EMAIL_HOST": "smtp.example.test",
        "EMAIL_PORT": "2525",
        "EMAIL_HOST_USER": "main",
        "EMAIL_HOST_PASSWORD": "main-secret",
        "EMAIL_USE_TLS": "0",
        "EMAIL_USE_SSL": "1",
    }
    same = mailers_config(Env(base), debug=False)
    assert same["digests"]["OPTIONS"] == same["default"]["OPTIONS"]

    own = mailers_config(
        Env({**base, "DIGEST_EMAIL_HOST": "bulk.example.test", "DIGEST_EMAIL_PORT": "465"}),
        debug=False,
    )
    options = own["digests"]["OPTIONS"]
    assert (options["host"], options["port"]) == ("bulk.example.test", 465)
    assert (options["username"], options["password"]) == ("main", "main-secret")
    assert (options["use_tls"], options["use_ssl"]) == (False, True)
    assert own["default"]["OPTIONS"]["host"] == "smtp.example.test"

    only_digests = mailers_config(Env({"DIGEST_EMAIL_HOST": "bulk.example.test"}), debug=False)
    assert only_digests["digests"]["OPTIONS"]["port"] == 587
    assert only_digests["default"]["BACKEND"].endswith("dummy.EmailBackend")


def test_digest_password_file_overrides_main_password(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("digest-secret\n")
    environ = {
        "EMAIL_HOST": "smtp.example.test",
        "EMAIL_HOST_PASSWORD": "main-secret",
        "DIGEST_EMAIL_HOST_PASSWORD_FILE": str(secret),
    }

    config = mailers_config(Env(environ), debug=False)

    assert config["digests"]["OPTIONS"]["password"] == "digest-secret"
    assert config["default"]["OPTIONS"]["password"] == "main-secret"
    with pytest.raises(ImproperlyConfigured):
        mailers_config(Env({**environ, "DIGEST_EMAIL_HOST_PASSWORD": "x"}), debug=False)


def test_recipient_unsubscribe_token_roundtrip(digest):
    from rssphaser.digests import unsubscribe

    recipient = DigestRecipient.objects.get(digest=digest)
    token = unsubscribe.token_for(recipient)

    assert unsubscribe.recipient_for(token) == recipient
    assert unsubscribe.recipient_for(token + "x") is None
    assert unsubscribe.url_for(recipient).startswith(settings.PUBLIC_BASE_URL.rstrip("/"))
    assert Digest.objects.count() == 1
