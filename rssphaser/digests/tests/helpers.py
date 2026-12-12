from datetime import datetime

from rssphaser.articles.models import Article
from rssphaser.digests import services
from rssphaser.digests.models import Contact
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.models import Source


def make_review_digest(workspace, *, titles, subject):
    """A manual, review-mode digest with one recipient and one saved article per title."""
    collection = Collection.objects.create(workspace=workspace, name="Reading")
    contact = Contact.objects.create(workspace=workspace, name="Reader", email="r@example.test")
    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    for title in titles:
        article = Article.objects.create(
            source=source, dedup_id=title, title=title, content_hash="b" * 64
        )
        SavedArticle.objects.create(collection=collection, article=article)
    return services.save_digest(
        workspace,
        name="Weekly",
        collections=[collection],
        recipients=[contact],
        schedule="manual",
        send_time=datetime(2026, 1, 1, 8).time(),
        weekday=0,
        day_of_month=1,
        time_zone="UTC",
        mode="review",
        subject=subject,
        intro="",
        include_summaries=False,
        reply_to=None,
    )
