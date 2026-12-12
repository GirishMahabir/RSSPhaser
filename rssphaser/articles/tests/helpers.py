from django.utils import timezone

from rssphaser.articles.models import Article, InboxItem
from rssphaser.sources.models import Source, Subscription

NOW = timezone.now()


def other_subscription(workspace, label="Blog", key="b"):
    """A subscription of its own; `key` makes its source differ from the other ones."""
    source = Source.objects.create(kind="rss", config={}, fetch_key=key * 64)
    return Subscription.objects.create(workspace=workspace, source=source, label=label)


def create_item(
    workspace,
    source,
    name,
    *,
    subscription=None,
    published_at=None,
    matched_at=NOW,
    matched_terms=(),
    score=0,
    **fields,
):
    """An article of `source` and the inbox item that matched it; `fields` go to the article."""
    article = Article.objects.create(
        source=source,
        dedup_id=name,
        title=fields.pop("title", name),
        content_hash="b" * 64,
        published_at=published_at,
        **fields,
    )
    return InboxItem.objects.create(
        workspace=workspace,
        article=article,
        subscription=subscription,
        matched_terms=list(matched_terms),
        score=score,
        matched_at=matched_at,
    )


def add_item(workspace, subscription, name, **fields):
    """An item of `subscription`, published now and matched on one term unless `fields` say not."""
    fields.setdefault("published_at", NOW)
    fields.setdefault("matched_terms", ["term"])
    return create_item(workspace, subscription.source, name, subscription=subscription, **fields)
