from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from rssphaser.accounts.permissions import workspace_role_or_404
from rssphaser.core.view_helpers import report_refused
from rssphaser.library import services
from rssphaser.library.forms import CollectionForm
from rssphaser.library.permissions import can_create_collections, collections_enabled_or_404
from rssphaser.library.view_helpers import NAV_SECTION, load_collection, render_detail


def _list_context(membership, form) -> dict:
    workspace = membership.workspace
    return {
        "workspace": workspace,
        "collections": services.collections_with_counts(workspace),
        "shares": services.shares_outside_workspaces(membership.user),
        "form": form,
        "can_create": can_create_collections(membership),
        "nav_section": NAV_SECTION,
    }


def _render_list(request, membership, form):
    return render(request, "library/list.html", _list_context(membership, form))


@login_required
def collection_list(request, slug):
    collections_enabled_or_404()
    membership = workspace_role_or_404(request.user, slug)
    return _render_list(request, membership, CollectionForm(workspace=membership.workspace))


@login_required
@require_http_methods(["GET", "POST"])
def collection_new(request, slug):
    collections_enabled_or_404()
    membership = workspace_role_or_404(request.user, slug, "admin")
    if request.method == "GET":
        return redirect("collection_list", slug=slug)
    form = CollectionForm(request.POST, workspace=membership.workspace)
    if form.is_valid():
        data = form.cleaned_data
        try:
            collection = services.create_collection(
                membership.workspace, data["name"], data["description"]
            )
        except ValidationError as error:  # the workspace has all the collections it may have
            report_refused(request, error)
            return redirect("collection_list", slug=slug)
        messages.success(request, _("Collection created."))
        return redirect("collection_detail", slug=slug, pk=collection.pk)
    return _render_list(request, membership, form)


@login_required
@never_cache  # a feed address may be shown on it, once
def collection_detail(request, slug, pk):
    workspace, access = load_collection(request, slug, pk)
    return render_detail(request, workspace, access)


@login_required
@require_POST
def collection_edit(request, slug, pk):
    workspace, access = load_collection(request, slug, pk, "owner")
    collection = access.collection
    form = CollectionForm(request.POST, workspace=collection.workspace, instance=collection)
    if not form.is_valid():
        return render_detail(request, workspace, access, rename_form=form)
    data = form.cleaned_data
    services.update_collection(collection, name=data["name"], description=data["description"])
    messages.success(request, _("Collection updated."))
    return redirect("collection_detail", slug=slug, pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def collection_delete(request, slug, pk):
    """Confirmation page on GET; deletes on POST."""
    workspace, access = load_collection(request, slug, pk, "owner")
    collection = access.collection
    if request.method == "POST":
        services.delete_collection(collection)
        messages.success(request, _("Collection deleted."))
        return redirect("collection_list", slug=slug)
    usage = services.collection_usage(collection)
    context = {
        "workspace": workspace,
        "collection": collection,
        "rules": usage.rules,
        "digests": usage.digests,
        "nav_section": NAV_SECTION,
    }
    return render(request, "library/confirm_delete.html", context)
