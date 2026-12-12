from urllib.parse import parse_qsl, urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.functional import SimpleLazyObject
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers

from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.articles import grouping, services
from rssphaser.articles.forms import ORDER_PRIORITY, InboxFilterForm
from rssphaser.core.models import InstanceSettings
from rssphaser.core.view_helpers import report_invalid
from rssphaser.library import items as library_items
from rssphaser.library.forms import NoteForm
from rssphaser.library.permissions import collections_for
from rssphaser.sources.content import safe_link

PAGE_SIZE = 50
HTMX_HEADER = "HX-Request"  # these pages answer a fragment to htmx and a whole page otherwise

# What each per-item and bulk action does, by the name in the URL or the posted form.
MARK_ACTIONS = {
    "read": services.mark_read,
    "dismiss": services.dismiss,
    "undo": services.undo_dismiss,
}
# Saving is not a mark: it needs a target collection and can be refused.
BULK_ACTIONS = ("read", "dismiss", "save")
# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "inbox"


def _load_item(request, slug, pk):
    """The workspace and its item `pk` with the user's marks; 404 for outsiders and other
    workspaces' items."""
    workspace = member_workspace_or_404(request.user, slug)
    # The page that follows shows no Saved chip for this item, so the flag is not needed.
    items = services.items_for(workspace, request.user, collections_enabled=False)
    item = get_object_or_404(items, pk=pk)
    return workspace, item


def _collections_enabled() -> bool:
    return InstanceSettings.get().collections_enabled


def _save_targets(user):
    """The collections the user may save into, empty while the switch is off. Lazy, and the
    templates ask for it only when `collections_enabled` is true, so a switched-off instance
    pays no query for it."""

    def load() -> list:
        targets = collections_for(user, "editor").select_related("workspace")
        return list(targets.order_by("name_key", "pk"))

    return SimpleLazyObject(load)


def _decorate(items: list, workspace) -> list:
    """Add what the row and the preview show beyond the stored item: the badges and the other
    sources that reported it. Every inbox render path (page, htmx row, preview) calls this, so a
    row never differs between them."""
    services.with_signals(items)
    related = grouping.related_items(workspace, items)
    for item in items:
        item.related = related.get(item.pk)
    return items


def _list_context(request, workspace) -> dict:
    form = InboxFilterForm(request.GET, workspace=workspace)
    form.is_valid()  # invalid choices are left out of cleaned_data, so they filter nothing
    visible = services.visible_items(
        workspace, request.user, collections_enabled=_collections_enabled()
    )
    items = services.filter_items(visible, workspace, form.cleaned_data)
    by_priority = form.cleaned_data.get("order") == ORDER_PRIORITY
    if by_priority:
        items = services.by_priority(items)
    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))
    page.object_list = _decorate(list(page.object_list), workspace)
    query = request.GET.copy()
    query.pop("page", None)
    return {
        "workspace": workspace,
        "form": form,
        "by_priority": by_priority,
        "page": page,
        "unread_count": services.unread_count(workspace, request.user),
        "filter_query": query.urlencode(),
        "return_query": request.GET.urlencode(),
        "selected_pk": None,
        "save_targets": _save_targets(request.user),
        "nav_section": NAV_SECTION,
    }


def _preview_context(item, user, workspace) -> dict:
    related = grouping.related_list(workspace, item.related) if item.related else []
    return {
        "related_items": related,
        "save_targets": _save_targets(user),
        "preview_item": item,
        "selected_pk": item.pk,
        "original_link": safe_link(item.article.link),
    }


def _render_inbox(request, workspace, *, preview=None):
    context = _list_context(request, workspace)
    if preview is not None:
        context.update(_preview_context(preview, request.user, workspace))
    return render(request, "articles/inbox.html", context)


def _back_to_inbox(request, workspace):
    """Redirect to the inbox with the filters and page the member came from."""
    pairs = parse_qsl(request.POST.get("return_query", ""))
    url = reverse("inbox", kwargs={"slug": workspace.slug})
    if pairs:
        url = f"{url}?{urlencode(pairs)}"
    return redirect(url)


@login_required
@require_GET
@vary_on_headers(HTMX_HEADER)
def inbox(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    return _render_inbox(request, workspace)


@login_required
@require_GET
@vary_on_headers(HTMX_HEADER)
def inbox_preview(request, slug, pk):
    """Show an article's stored HTML and mark it read for the viewer."""
    workspace, item = _load_item(request, slug, pk)
    services.mark_read(request.user, workspace, [item.pk])
    item.is_read = True
    _decorate([item], workspace)
    if request.htmx:
        context = _preview_context(item, request.user, workspace)
        context.update(workspace=workspace, oob=True)
        return render(request, "articles/_preview.html", context)
    return _render_inbox(request, workspace, preview=item)


@login_required
@require_POST
def inbox_item_action(request, slug, pk, action):
    workspace, item = _load_item(request, slug, pk)
    MARK_ACTIONS[action](request.user, workspace, [item.pk])
    if not request.htmx:
        return _back_to_inbox(request, workspace)
    items = services.items_for(workspace, request.user, collections_enabled=_collections_enabled())
    item = _decorate([items.get(pk=pk)], workspace)[0]
    context = {
        "workspace": workspace,
        "item": item,
        "return_query": request.POST.get("return_query", ""),
    }
    return render(request, "articles/_item.html", context)


def _posted_ids(request) -> list[int]:
    return [int(value) for value in request.POST.getlist("ids") if value.isdecimal()]


@login_required
@require_POST
def inbox_bulk(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    action = request.POST.get("action")
    if action not in BULK_ACTIONS:
        return HttpResponseBadRequest()
    if action == "save":
        _save_items(request, workspace, _posted_ids(request))
    else:
        MARK_ACTIONS[action](request.user, workspace, _posted_ids(request))
    return _back_to_inbox(request, workspace)


def _target_collection_or_404(request):
    """The posted collection when the user may add articles to it; 404 otherwise, so a
    collection the user cannot reach is not revealed."""
    posted = request.POST.get("collection", "")
    if not posted.isdecimal():
        raise Http404
    return get_object_or_404(collections_for(request.user, "editor"), pk=int(posted))


def _save_items(request, workspace, item_ids) -> None:
    collection = _target_collection_or_404(request)
    note_form = NoteForm(request.POST)
    if not note_form.is_valid():  # the note may reach a client's digest, so it has the same limit
        report_invalid(request, note_form)
        return
    saved_count = library_items.save_inbox_items(
        request.user,
        workspace,
        item_ids,
        collection,
        client_note=note_form.cleaned_data["client_note"],
    )
    message = ngettext(
        "Saved %(count)d article to %(collection)s.",
        "Saved %(count)d articles to %(collection)s.",
        saved_count,
    )
    messages.success(request, message % {"count": saved_count, "collection": collection.name})


@login_required
@require_POST
def inbox_save(request, slug, pk):
    workspace, item = _load_item(request, slug, pk)
    _save_items(request, workspace, [item.pk])
    return _back_to_inbox(request, workspace)
