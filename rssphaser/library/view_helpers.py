"""What the collection views share: loading a collection with the viewer's access, rendering
the detail page with all its sections, redirecting back to one, and reporting errors."""

from django.shortcuts import redirect, render
from django.urls import reverse

from rssphaser.accounts.models import Workspace
from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.feeds import services as feeds_services
from rssphaser.feeds.forms import CollectionFeedLinkForm
from rssphaser.library import autosave, items, services
from rssphaser.library.forms import (
    AddLinkForm,
    CollectionForm,
    CommentForm,
    NoteForm,
    RuleForm,
    ShareForm,
    TransferForm,
)
from rssphaser.library.models import SavedArticle
from rssphaser.library.permissions import CollectionAccess, collection_role_or_404, collections_for

# The navigation entry the collection pages belong to (see includes/nav.html).
NAV_SECTION = "collections"


def load_collection(request, slug, pk, minimum="viewer") -> tuple[Workspace, CollectionAccess]:
    """Both checks every collection page needs: the viewer belongs to workspace `slug`, and
    reaches collection `pk` at `minimum` or better. Either failing is a 404."""
    workspace = member_workspace_or_404(request.user, slug)
    return workspace, collection_role_or_404(request.user, pk, minimum)


def back_to(slug, pk, section, undo_pk=None):
    """Redirect to a section of the collection page; `undo_pk` makes the items section offer to
    put that removed row back."""
    address = reverse("collection_detail", kwargs={"slug": slug, "pk": pk})
    if undo_pk is not None:
        address += f"?undo={undo_pk}"
    return redirect(f"{address}#{section}")


def _removed_item_to_undo(request, collection) -> SavedArticle | None:
    """The row named by ``?undo=`` after a remove, if it is still removed. Carrying the id in
    the redirect keeps the page stateless: no session data to expire or leak."""
    undo_pk = request.GET.get("undo", "")
    if not undo_pk.isdigit():
        return None
    removed = collection.saved_articles.filter(pk=undo_pk, removed_at__isnull=False)
    return removed.select_related("article").first()


def _items_context(request, access) -> dict:
    """What the items section needs. Move targets are looked up once for the whole page, not
    per item."""
    collection = access.collection
    context = {
        "items": items.visible_items(collection),
        "can_edit": access.can_edit,
        "note_form": NoteForm(),
        "add_link_form": AddLinkForm(),
        "comment_form": CommentForm(),
        "move_targets": [],
        "undo_item": None,
    }
    if access.can_edit:
        context["move_targets"] = list(
            collections_for(request.user, "editor").exclude(pk=collection.pk).order_by("name_key")
        )
        context["undo_item"] = _removed_item_to_undo(request, collection)
    return context


def _rules_context(access) -> dict:
    """The rules section is the owner's: everyone else gets no rules and no form."""
    if not access.is_owner:
        return {}
    return {
        "rules": autosave.rules_of(access.collection),
        "rule_form": RuleForm(workspace=access.collection.workspace),
    }


def _share_context(access) -> dict:
    """The share section is the owner's: everyone else gets no list and no forms."""
    if not access.is_owner:
        return {}
    collection = access.collection
    return {
        "shares": collection.shares.select_related("user").order_by("user__username_key"),
        "share_form": ShareForm(),
        "transfer_form": TransferForm(collection=collection),
        "digests": services.digests_using(collection),
    }


def _feeds_context(request, access) -> dict:
    """The feed links section is the owner's. A link created just before is shown once, then
    forgotten."""
    if not access.is_owner:
        return {}
    links = access.collection.feed_links.select_related("user").order_by("-created_at", "-pk")
    return {
        "feed_links": links,
        "feed_form": CollectionFeedLinkForm(),
        "new_feed_url": request.session.pop(feeds_services.NEW_URL_SESSION_KEY, ""),
    }


def render_detail(request, workspace, access, **extra):
    """The collection page; `extra` replaces a default, e.g. a form that holds errors."""
    collection = access.collection
    context = {
        "workspace": workspace,
        "collection": collection,
        "is_owner": access.is_owner,
        "item_count": services.item_count(collection),
        "share_count": collection.shares.count(),
        "nav_section": NAV_SECTION,
        **_items_context(request, access),
        **_rules_context(access),
        **_share_context(access),
        **_feeds_context(request, access),
        **extra,
    }
    context.setdefault(
        "rename_form", CollectionForm(workspace=collection.workspace, instance=collection)
    )
    return render(request, "library/detail.html", context)
