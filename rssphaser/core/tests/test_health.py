from django.db import OperationalError


def test_healthz_ok_without_details(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.content == b"ok"
    assert r["Content-Type"].startswith("text/plain")


def test_readyz_ready_when_migrated(client, db):
    r = client.get("/readyz")
    assert r.status_code == 200 and r.content == b"ready"


def test_readyz_hides_errors(client, db, monkeypatch):
    def boom():
        raise OperationalError("secret detail")

    # Scoped so the patch is undone before the db fixture's own teardown reconnects.
    with monkeypatch.context() as patch:
        patch.setattr("rssphaser.core.views.connection.ensure_connection", boom)
        r = client.get("/readyz")
    assert r.status_code == 503 and r.content == b"not ready"


def test_readyz_not_ready_with_pending_migrations(client, db, monkeypatch):
    monkeypatch.setattr(
        "rssphaser.core.views.MigrationExecutor.migration_plan",
        lambda self, targets: [("fake", False)],
    )
    r = client.get("/readyz")
    assert r.status_code == 503 and r.content == b"not ready"


def test_robots_txt_disallows_everything(client):
    r = client.get("/robots.txt")
    assert r.content == b"User-agent: *\nDisallow: /\n"
    assert r["Content-Type"].startswith("text/plain")
