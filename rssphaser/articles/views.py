from urllib.parse import parse_qsl, urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers

from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.articles import services
from rssphaser.articles.forms import InboxFilterForm
from rssphaser.sources.content import safe_link

PAGE_SIZE = 50
HTMX_HEADER = "HX-Request"  # these pages answer a fragment to htmx and a whole page otherwise

# What each per-item and bulk action does, by the name in the URL or the posted form.
MARK_ACTIONS = {
    "read": services.mark_read,
    "dismiss": services.dismiss,
    "undo": services.undo_dismiss,
}
BULK_ACTIONS = ("read", "dismiss")
# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "inbox"


def _load_item(request, slug, pk):
    """The workspace and its item `pk` with the user's marks; 404 for outsiders and other
    workspaces' items."""
    workspace = member_workspace_or_404(request.user, slug)
    item = get_object_or_404(services.items_for(workspace, request.user), pk=pk)
    return workspace, item


def _list_context(request, workspace) -> dict:
    form = InboxFilterForm(request.GET, workspace=workspace)
    form.is_valid()  # invalid choices are left out of cleaned_data, so they filter nothing
    items = services.filter_items(
        services.visible_items(workspace, request.user), workspace, form.cleaned_data
    )
    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return {
        "workspace": workspace,
        "form": form,
        "page": page,
        "unread_count": services.unread_count(workspace, request.user),
        "filter_query": query.urlencode(),
        "return_query": request.GET.urlencode(),
        "selected_pk": None,
        "nav_section": NAV_SECTION,
    }


def _preview_context(item) -> dict:
    return {
        "preview_item": item,
        "selected_pk": item.pk,
        "original_link": safe_link(item.article.link),
    }


def _render_inbox(request, workspace, *, preview=None):
    context = _list_context(request, workspace)
    if preview is not None:
        context.update(_preview_context(preview))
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
    if request.htmx:
        context = {**_preview_context(item), "workspace": workspace, "oob": True}
        return render(request, "articles/_preview.html", context)
    return _render_inbox(request, workspace, preview=item)


@login_required
@require_POST
def inbox_item_action(request, slug, pk, action):
    workspace, item = _load_item(request, slug, pk)
    MARK_ACTIONS[action](request.user, workspace, [item.pk])
    if not request.htmx:
        return _back_to_inbox(request, workspace)
    item = services.items_for(workspace, request.user).get(pk=pk)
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
    MARK_ACTIONS[action](request.user, workspace, _posted_ids(request))
    return _back_to_inbox(request, workspace)
