"""Sharing and ownership transfer of a collection. Only an owner of the collection reaches
these views; everyone else gets a 404, checked on every request so a revoked or downgraded
user changes nothing."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from rssphaser.core.throttle import SHARE, throttled
from rssphaser.core.view_helpers import report_invalid
from rssphaser.library import sharing
from rssphaser.library.forms import ShareForm, ShareRoleForm, TransferForm
from rssphaser.library.view_helpers import back_to, load_collection, render_detail


def _back_to_share(slug, pk):
    return back_to(slug, pk, "share")


def _load_share(access, share_pk):
    """A share of this collection; one of another collection is a 404."""
    return get_object_or_404(access.collection.shares.select_related("user"), pk=share_pk)


@login_required
@require_POST
@throttled(SHARE)
def share_new(request, slug, pk):
    workspace, access = load_collection(request, slug, pk, "owner")
    form = ShareForm(request.POST)
    if not form.is_valid():
        return render_detail(request, workspace, access, share_form=form)
    data = form.cleaned_data
    try:
        sharing.share(access.collection, data["identifier"], data["role"], request=request)
    except sharing.SharingError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Collection shared."))
    return _back_to_share(slug, pk)


@login_required
@require_POST
def share_role(request, slug, pk, share_pk):
    _workspace, access = load_collection(request, slug, pk, "owner")
    share = _load_share(access, share_pk)
    form = ShareRoleForm(request.POST)
    if form.is_valid():
        sharing.set_role(share, form.cleaned_data["role"], request=request)
        messages.success(request, _("Role changed."))
    else:
        report_invalid(request, form)
    return _back_to_share(slug, pk)


@login_required
@require_POST
def share_delete(request, slug, pk, share_pk):
    _workspace, access = load_collection(request, slug, pk, "owner")
    sharing.unshare(_load_share(access, share_pk), request=request)
    messages.success(request, _("Sharing stopped."))
    return _back_to_share(slug, pk)


@login_required
@require_POST
def collection_transfer(request, slug, pk):
    workspace, access = load_collection(request, slug, pk, "owner")
    form = TransferForm(request.POST, collection=access.collection)
    if not form.is_valid():
        return render_detail(request, workspace, access, transfer_form=form)
    new_owner = form.cleaned_data["share"].user
    try:
        sharing.transfer(access.collection, new_owner, request=request)
    except sharing.SharingError as error:
        messages.error(request, str(error))
        return _back_to_share(slug, pk)
    messages.success(request, _("Collection handed over."))
    return redirect("collection_list", slug=slug)
