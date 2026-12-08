"""Auto-save rules of a collection. Only an owner of the collection manages them; everyone else
gets a 404, like for any owner action."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from rssphaser.core.throttle import APPLY_RULE, throttled
from rssphaser.library import autosave
from rssphaser.library.forms import RuleForm
from rssphaser.library.views import _load_collection, _render_detail


def _back_to_rules(slug, pk):
    address = reverse("collection_detail", kwargs={"slug": slug, "pk": pk})
    return redirect(f"{address}#rules")


def _load_rule(access, rule_pk):
    """A rule of this collection; a rule saving elsewhere is a 404."""
    return get_object_or_404(access.collection.auto_save_rules, pk=rule_pk)


@login_required
@require_POST
def rule_new(request, slug, pk):
    workspace, access = _load_collection(request, slug, pk, "owner")
    form = RuleForm(request.POST, workspace=access.collection.workspace)
    if not form.is_valid():
        return _render_detail(request, workspace, access, rule_form=form)
    try:
        autosave.create_rule(access.collection, **form.cleaned_data)
    except ValidationError as error:  # the workspace has all the rules it may have
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, _("Rule added."))
    return _back_to_rules(slug, pk)


@login_required
@require_POST
def rule_toggle(request, slug, pk, rule_pk):
    _workspace, access = _load_collection(request, slug, pk, "owner")
    rule = _load_rule(access, rule_pk)
    autosave.set_enabled(rule, not rule.enabled)
    return _back_to_rules(slug, pk)


@login_required
@require_POST
def rule_delete(request, slug, pk, rule_pk):
    _workspace, access = _load_collection(request, slug, pk, "owner")
    autosave.delete_rule(_load_rule(access, rule_pk))
    messages.success(request, _("Rule deleted."))
    return _back_to_rules(slug, pk)


@login_required
@require_POST
@throttled(APPLY_RULE)
def rule_apply(request, slug, pk, rule_pk):
    _workspace, access = _load_collection(request, slug, pk, "owner")
    saved = autosave.apply_to_recent(_load_rule(access, rule_pk))
    messages.success(
        request,
        ngettext("%(count)d article saved.", "%(count)d articles saved.", saved) % {"count": saved},
    )
    return _back_to_rules(slug, pk)
