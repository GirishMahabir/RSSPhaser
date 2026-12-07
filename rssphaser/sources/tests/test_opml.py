import pytest

from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.opml import OpmlError, export_opml, parse_opml

SAMPLE = b"""<?xml version="1.0"?>
<opml version="2.0"><head><title>Feeds</title></head><body>
  <outline text="Tech">
    <outline text="Wire" type="rss" xmlUrl="https://example.org/wire.xml"/>
    <outline title="Blog" xmlUrl="https://example.org/blog.xml"/>
  </outline>
  <outline text="Folder without feed"/>
</body></opml>"""

ENTITY_BOMB = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>
<opml version="2.0"><body><outline text="&lol2;" xmlUrl="https://example.org/a.xml"/></body></opml>"""


def test_parse_reads_nested_outlines_with_a_feed_address():
    assert parse_opml(SAMPLE) == [
        ("Wire", "https://example.org/wire.xml"),
        ("Blog", "https://example.org/blog.xml"),
    ]


@pytest.mark.parametrize("data", [ENTITY_BOMB, b"not xml at all", b"<html><body/></html>", b""])
def test_parse_refuses_attacks_and_other_documents(data):
    with pytest.raises(OpmlError):
        parse_opml(data)


def make_subscription(workspace, url, label):
    source = Source.objects.create(kind="rss", config={"url": url}, fetch_key=url, display_url=url)
    return Subscription.objects.create(workspace=workspace, source=source, label=label)


@pytest.mark.django_db
def test_export_round_trips_and_escapes(django_user_model):
    workspace = django_user_model.objects.create_user("alice").personal_workspace
    make_subscription(workspace, "https://example.org/a.xml?x=1&y=2", 'A & "B" <c>')
    github = Source.objects.create(kind="github_advisories", config={}, fetch_key="g")
    Subscription.objects.create(workspace=workspace, source=github, label="Advisories")

    rss_subscriptions = Subscription.objects.filter(workspace=workspace, source__kind="rss")

    data = export_opml(rss_subscriptions.select_related("source"))

    assert parse_opml(data) == [('A & "B" <c>', "https://example.org/a.xml?x=1&y=2")]
