"""The articles a digest edition holds. Task 7 adds freezing a run to this file."""

from datetime import datetime

from rssphaser.digests.models import Digest, DigestRunItem
from rssphaser.library.items import live
from rssphaser.library.models import SavedArticle

# How much of an article's plain text a summary shows.
SUMMARY_LENGTH = 300


def snapshot_items(digest: Digest, since: datetime | None, until: datetime) -> list[DigestRunItem]:
    """Unsaved items for the articles saved to the digest's collections in (since, until].

    Only collections of the digest's own workspace count, whatever is attached to the digest:
    a collection another workspace owns is never read. Removed rows are left out.
    """
    own_collections = digest.collections.filter(workspace=digest.workspace)
    saved = SavedArticle.objects.filter(live(), collection__in=own_collections, added_at__lte=until)
    if since is not None:
        saved = saved.filter(added_at__gt=since)
    saved = saved.select_related("article", "collection")
    saved = saved.order_by("collection_id", "position", "pk")
    return [_item(digest, row, position) for position, row in enumerate(saved)]


def _item(digest: Digest, saved: SavedArticle, position: int) -> DigestRunItem:
    return DigestRunItem(
        saved_article=saved,
        collection_name=saved.collection.name,
        title=saved.article.title,
        link=saved.link,
        source_label=saved.source_label,
        published_at=saved.article.published_at,
        client_note=saved.client_note,
        summary=_summary(digest, saved),
        position=position,
    )


def _summary(digest: Digest, saved: SavedArticle) -> str:
    """The start of the article's plain text, only when the digest asks for summaries."""
    if not digest.include_summaries:
        return ""
    return saved.article.text[:SUMMARY_LENGTH]
