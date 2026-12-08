"""Actions on the items of a collection. Every action needs editor, loads the row through its
collection (so another collection's row is a 404) and answers with a redirect to the page."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from rssphaser.core.throttle import ADD_BY_LINK, throttled
from rssphaser.library import by_link, items
from rssphaser.library.forms import AddLinkForm, CommentForm, MoveForm, NoteForm
from rssphaser.library.models import Comment, SavedArticle
from rssphaser.library.permissions import collections_for
from rssphaser.library.views import _load_collection, _render_detail


def _back_to_items(slug, pk, undo_pk=None):
    """Back to the items section; `undo_pk` makes the page offer to put that row back."""
    address = reverse("collection_detail", kwargs={"slug": slug, "pk": pk})
    if undo_pk is not None:
        address += f"?undo={undo_pk}"
    return redirect(f"{address}#items")


def _load_item(request, slug, pk, item_pk, *, removed=False):
    """The editor's collection and the row `item_pk` in it; a row of another collection, or one
    in the wrong removed state, is a 404."""
    _workspace, access = _load_collection(request, slug, pk, "editor")
    rows = SavedArticle.objects.select_related("article", "collection")
    rows = rows.filter(collection=access.collection, pk=item_pk)
    rows = rows.filter(removed_at__isnull=not removed)
    return access, get_object_or_404(rows)


def _report_invalid(request, form) -> None:
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)


@login_required
@require_POST
def item_note(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    form = NoteForm(request.POST)
    if form.is_valid():
        items.set_note(saved, form.cleaned_data["client_note"])
        messages.success(request, _("Client note saved."))
    else:
        _report_invalid(request, form)
    return _back_to_items(slug, pk)


@login_required
@require_POST
def item_up(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    items.move_up(saved)
    return _back_to_items(slug, pk)


@login_required
@require_POST
def item_down(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    items.move_down(saved)
    return _back_to_items(slug, pk)


@login_required
@require_POST
def item_remove(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    items.remove(saved)
    messages.info(request, _('Removed "%(title)s".') % {"title": saved.article.title})
    return _back_to_items(slug, pk, undo_pk=saved.pk)


@login_required
@require_POST
def item_undo(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk, removed=True)
    if items.undo_remove(saved):
        messages.success(request, _("Article put back."))
    else:
        messages.error(request, _("The undo window has passed; this article cannot be put back."))
    return _back_to_items(slug, pk)


@login_required
@require_POST
def item_move(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    targets = collections_for(request.user, "editor").exclude(pk=access.collection.pk)
    form = MoveForm(request.POST, targets=targets)
    if not form.is_valid():
        raise Http404  # a target the user cannot edit looks the same as one that does not exist
    target = form.cleaned_data["target"]
    items.move_to(saved, target)
    messages.success(request, _('Moved to "%(name)s".') % {"name": target.name})
    return _back_to_items(slug, pk)


@login_required
@require_POST
def comment_add(request, slug, pk, item_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    form = CommentForm(request.POST)
    if form.is_valid():
        items.add_comment(saved, request.user, form.cleaned_data["text"])
        messages.success(request, _("Comment added."))
    else:
        _report_invalid(request, form)
    return _back_to_items(slug, pk)


@login_required
@require_POST
def comment_delete(request, slug, pk, item_pk, comment_pk):
    access, saved = _load_item(request, slug, pk, item_pk)
    comment = get_object_or_404(Comment, pk=comment_pk, saved_article=saved)
    if comment.author_id != request.user.pk and access.role != "owner":
        raise Http404
    items.delete_comment(comment)
    messages.success(request, _("Comment deleted."))
    return _back_to_items(slug, pk)


@login_required
@require_POST
@throttled(ADD_BY_LINK)
def collection_add_link(request, slug, pk):
    workspace, access = _load_collection(request, slug, pk, "editor")
    form = AddLinkForm(request.POST)
    if form.is_valid():
        try:
            _save_link(request, access.collection, form.cleaned_data)
        except by_link.LinkError as error:
            form.add_error("url", str(error))
        else:
            return _back_to_items(slug, pk)
    return _render_detail(request, workspace, access, add_link_form=form)


def _save_link(request, collection, data) -> None:
    """Fetch the page if it is new, then save its article through the one save path."""
    article = by_link.article_for_link(data["url"])
    _saved, created = items.save_article(
        collection,
        article,
        via=SavedArticle.Via.LINK,
        added_by=request.user,
        client_note=data["client_note"],
        source_label=by_link.link_host(data["url"].strip()),
    )
    if created:
        messages.success(request, _("Article added."))
    else:
        messages.info(request, _("This article is already in the collection."))
