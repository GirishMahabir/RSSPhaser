from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from rssphaser.accounts.models import ROLE_RANK as WORKSPACE_ROLE_RANK
from rssphaser.accounts.models import Workspace
from rssphaser.accounts.permissions import member_workspace_or_404, workspace_role_or_404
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
from rssphaser.library.permissions import (
    ROLE_RANK,
    CollectionAccess,
    collection_role_or_404,
    collections_enabled_or_404,
    collections_for,
)

EDITOR_RANK = ROLE_RANK["editor"]

# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "collections"


def _load_collection(request, slug, pk, minimum="viewer") -> tuple[Workspace, CollectionAccess]:
    """Both checks every collection page needs: the viewer belongs to workspace `slug`, and
    reaches collection `pk` at `minimum` or better. Either failing is a 404."""
    workspace = member_workspace_or_404(request.user, slug)
    return workspace, collection_role_or_404(request.user, pk, minimum)


def _can_create(membership) -> bool:
    return WORKSPACE_ROLE_RANK[membership.role] >= WORKSPACE_ROLE_RANK["admin"]


def _list_context(membership, form) -> dict:
    workspace = membership.workspace
    return {
        "workspace": workspace,
        "collections": services.collections_with_counts(workspace),
        "shares": services.shares_outside_workspaces(membership.user),
        "form": form,
        "can_create": _can_create(membership),
        "nav_section": NAV_SECTION,
    }


def _render_list(request, membership, form):
    return render(request, "library/list.html", _list_context(membership, form))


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
    can_edit = ROLE_RANK[access.role] >= EDITOR_RANK
    context = {
        "items": items.visible_items(collection),
        "can_edit": can_edit,
        "note_form": NoteForm(),
        "add_link_form": AddLinkForm(),
        "comment_form": CommentForm(),
        "move_targets": [],
        "undo_item": None,
    }
    if can_edit:
        context["move_targets"] = list(
            collections_for(request.user, "editor").exclude(pk=collection.pk).order_by("name_key")
        )
        context["undo_item"] = _removed_item_to_undo(request, collection)
    return context


def _rules_context(workspace, access) -> dict:
    """The rules section is the owner's: everyone else gets no rules and no form."""
    if access.role != "owner":
        return {}
    return {
        "rules": autosave.rules_of(access.collection),
        "rule_form": RuleForm(workspace=access.collection.workspace),
    }


def _share_context(access) -> dict:
    """The share section is the owner's: everyone else gets no list and no forms."""
    if access.role != "owner":
        return {}
    collection = access.collection
    return {
        "shares": collection.shares.select_related("user").order_by("user__username_key"),
        "share_form": ShareForm(),
        "transfer_form": TransferForm(collection=collection),
    }


def _render_detail(request, workspace, access, **extra):
    collection = access.collection
    context = {
        "workspace": workspace,
        "collection": collection,
        "is_owner": access.role == "owner",
        "item_count": services.item_count(collection),
        "share_count": collection.shares.count(),
        "nav_section": NAV_SECTION,
        **_items_context(request, access),
        **_rules_context(workspace, access),
        **_share_context(access),
        **extra,
    }
    context.setdefault(
        "rename_form", CollectionForm(workspace=collection.workspace, instance=collection)
    )
    return render(request, "library/detail.html", context)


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
            messages.error(request, " ".join(error.messages))
            return redirect("collection_list", slug=slug)
        messages.success(request, _("Collection created."))
        return redirect("collection_detail", slug=slug, pk=collection.pk)
    return _render_list(request, membership, form)


@login_required
def collection_detail(request, slug, pk):
    workspace, access = _load_collection(request, slug, pk)
    return _render_detail(request, workspace, access)


@login_required
@require_POST
def collection_edit(request, slug, pk):
    workspace, access = _load_collection(request, slug, pk, "owner")
    collection = access.collection
    form = CollectionForm(request.POST, workspace=collection.workspace, instance=collection)
    if not form.is_valid():
        return _render_detail(request, workspace, access, rename_form=form)
    data = form.cleaned_data
    services.update_collection(collection, name=data["name"], description=data["description"])
    messages.success(request, _("Collection updated."))
    return redirect("collection_detail", slug=slug, pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def collection_delete(request, slug, pk):
    """Confirmation page on GET; deletes on POST."""
    workspace, access = _load_collection(request, slug, pk, "owner")
    collection = access.collection
    if request.method == "POST":
        services.delete_collection(collection)
        messages.success(request, _("Collection deleted."))
        return redirect("collection_list", slug=slug)
    context = {
        "workspace": workspace,
        "collection": collection,
        "rules": services.collection_usage(collection),
        "nav_section": NAV_SECTION,
    }
    return render(request, "library/confirm_delete.html", context)
