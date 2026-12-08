"""v1 bookmarks: the old paths answer with a plain 302 to their v2 pages, so they can change."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.filtering.services import ensure_general_list


@login_required
def sources(request):
    workspace = ensure_personal_workspace(request.user)
    return redirect("source_list", slug=workspace.slug)


@login_required
def keywords(request):
    workspace = ensure_personal_workspace(request.user)
    general_list = ensure_general_list(workspace)
    return redirect("wordlist_detail", slug=workspace.slug, pk=general_list.pk)
