from rssphaser.accounts.models import WorkspaceMember
from rssphaser.articles.models import Article
from rssphaser.library.models import SavedArticle
from rssphaser.sources.models import Source


def join(workspace, user, role):
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)


def save_article(collection, key="one", **fields):
    """A saved article in the collection, on one shared source."""
    source = Source.objects.get_or_create(kind="rss", config={}, fetch_key="a" * 64)[0]
    article = Article.objects.create(source=source, dedup_id=key, title=key, content_hash="b" * 64)
    return SavedArticle.objects.create(collection=collection, article=article, **fields)
