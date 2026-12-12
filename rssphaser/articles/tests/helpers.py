from django.utils import timezone

from rssphaser.articles.models import Article, InboxItem

NOW = timezone.now()


def add_item(workspace, subscription, name, **fields):
    published_at = fields.pop("published_at", NOW)
    matched_at = fields.pop("matched_at", NOW)
    matched_terms = fields.pop("matched_terms", ["term"])
    score = fields.pop("score", 0)
    article = Article.objects.create(
        source=subscription.source,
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
        matched_terms=matched_terms,
        score=score,
        matched_at=matched_at,
    )
