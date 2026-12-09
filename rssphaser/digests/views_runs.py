"""A digest's runs: the draft review page, the delivery history and what happens from them."""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers
from django_htmx.http import HttpResponseClientRedirect

from rssphaser.core.throttle import DIGEST_TEST, throttled
from rssphaser.core.view_helpers import report_invalid, report_refused
from rssphaser.digests import runs, schedule
from rssphaser.digests.forms import ApproveForm, IntroForm, TokenForm
from rssphaser.digests.models import DigestRun
from rssphaser.digests.permissions import digest_or_404, run_item_or_404, run_or_404
from rssphaser.digests.view_helpers import (
    NAV_SECTION,
    framed_by_this_site,
    load_workspace,
    preview_body,
    send_test_and_report,
)

HTMX_HEADER = "HX-Request"  # the item controls answer a fragment to htmx and a redirect otherwise

# The history page lists this many of the newest runs.
RUNS_SHOWN = 50


def _load_run(request, slug, run_pk):
    workspace = load_workspace(request, slug)
    return workspace, run_or_404(workspace, run_pk)


def _preview_src(workspace, run, state) -> str:
    """The preview body's address, with the draft's state, so the frame reloads after each
    change instead of showing a cached email."""
    address = reverse("run_preview_body", args=[workspace.slug, run.pk])
    return f"{address}?v={state}"


def _items_context(workspace, run) -> dict:
    items = runs.ordered_items(run)
    state = runs.items_state(items)
    return {
        "workspace": workspace,
        "run": run,
        "items": items,
        "reviewed_state": state,
        "preview_src": _preview_src(workspace, run, state),
        "included_count": sum(1 for item in items if item.included),
    }


def _to_review(slug, run_pk, section=""):
    address = reverse("run_review", args=[slug, run_pk])
    return redirect(f"{address}#{section}" if section else address)


def _period(run: DigestRun) -> str:
    return schedule.period_label(run.window_start, run.window_end, run.digest.time_zone)


@login_required
def digest_runs(request, slug, pk):
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    included = Count("items", filter=Q(items__included=True))
    newest = digest.runs.annotate(included_count=included).order_by("-created_at", "-pk")
    context = {
        "workspace": workspace,
        "digest": digest,
        "runs": newest[:RUNS_SHOWN],
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/runs.html", context)


@login_required
def run_review(request, slug, run_pk):
    """The draft review while the run is a draft; its delivery history after that."""
    workspace, run = _load_run(request, slug, run_pk)
    context = {
        "workspace": workspace,
        "run": run,
        "digest": run.digest,
        "period": _period(run),
        "nav_section": NAV_SECTION,
    }
    if run.status != DigestRun.Status.DRAFT:
        context["emails"] = run.emails.order_by("email", "pk")
        return render(request, "digests/run_detail.html", context)
    context.update(_items_context(workspace, run))
    context["approve_token"] = uuid.uuid4()
    return render(request, "digests/review.html", context)


@login_required
@framed_by_this_site
def run_preview_body(request, slug, run_pk):
    """The email as this run would send it, from the run's own items."""
    _workspace, run = _load_run(request, slug, run_pk)
    return preview_body(
        run.digest,
        runs.ordered_items(run),
        intro=run.intro,
        subject=run.subject,
        period=_period(run),
    )


@login_required
@require_POST
@throttled(DIGEST_TEST)
def run_test_send(request, slug, run_pk):
    workspace, run = _load_run(request, slug, run_pk)
    send_test_and_report(
        request,
        workspace,
        run.digest,
        runs.ordered_items(run),
        intro=run.intro,
        subject=run.subject,
        period=_period(run),
    )
    return _to_review(slug, run_pk)


def _refused_not_a_draft(request, slug, run_pk):
    """Nothing changed: the run was approved or skipped meanwhile."""
    messages.error(request, _("This run is no longer a draft, so it can no longer be changed."))
    if request.htmx:
        return HttpResponseClientRedirect(reverse("run_review", args=[slug, run_pk]))
    return _to_review(slug, run_pk)


def _answer_items(request, workspace, run):
    """The items section (and the reloaded preview frame) for htmx, a redirect otherwise."""
    if not request.htmx:
        return _to_review(workspace.slug, run.pk, "items")
    return render(request, "digests/_review_update.html", _items_context(workspace, run))


def _change_item(request, slug, run_pk, item_pk, change):
    """Apply `change(run, item)` to an item of a draft and answer; `change` returns False when
    the run is no longer a draft."""
    workspace, run = _load_run(request, slug, run_pk)
    item = run_item_or_404(run, item_pk)
    if not change(run, item):
        return _refused_not_a_draft(request, slug, run_pk)
    return _answer_items(request, workspace, run)


@login_required
@require_POST
@vary_on_headers(HTMX_HEADER)
def run_item_included(request, slug, run_pk, item_pk):
    """Set an item's tick from the form's checkbox: a ticked box is posted, an unticked one is
    not, so a repeated request changes nothing more."""
    included = "included" in request.POST
    return _change_item(
        request, slug, run_pk, item_pk, lambda run, item: runs.set_included(run, item, included)
    )


@login_required
@require_POST
@vary_on_headers(HTMX_HEADER)
def run_item_up(request, slug, run_pk, item_pk):
    return _change_item(
        request, slug, run_pk, item_pk, lambda run, item: runs.move_item(run, item, -1)
    )


@login_required
@require_POST
@vary_on_headers(HTMX_HEADER)
def run_item_down(request, slug, run_pk, item_pk):
    return _change_item(
        request, slug, run_pk, item_pk, lambda run, item: runs.move_item(run, item, 1)
    )


@login_required
@require_POST
def run_intro(request, slug, run_pk):
    _workspace, run = _load_run(request, slug, run_pk)
    form = IntroForm(request.POST)
    if not form.is_valid():
        report_invalid(request, form)
    elif runs.set_intro(run, form.cleaned_data["intro"]):
        messages.success(request, _("Introduction saved."))
    else:
        return _refused_not_a_draft(request, slug, run_pk)
    return _to_review(slug, run_pk)


def _posted(request, form_class):
    """The cleaned data of an approve or send-now form (it carries a one-time token), or None
    with the problem shown."""
    form = form_class(request.POST)
    if not form.is_valid():
        messages.error(request, _("This form has expired. Reload the page and try again."))
        return None
    return form.cleaned_data


def _report_queued(request, run, queued_message) -> None:
    """Say what the approval did: queued the emails, or found nothing to send."""
    if run.status == DigestRun.Status.SKIPPED:
        messages.info(request, _("Nothing was included, so this period was skipped."))
    elif run.status == DigestRun.Status.DONE:
        messages.info(request, _("Nobody is subscribed, so nothing was sent."))
    else:
        messages.success(request, queued_message)


def _already_handled(request, slug, run_pk):
    messages.info(request, _("This run was already handled."))
    return _to_review(slug, run_pk)


def _refused(request, error, destination):
    """Show why a service refused (the daily email limit) and go to `destination`."""
    report_refused(request, error)
    return destination


@login_required
@require_POST
def run_approve(request, slug, run_pk):
    _workspace, run = _load_run(request, slug, run_pk)
    posted = _posted(request, ApproveForm)
    if posted is None:
        return _to_review(slug, run_pk)
    try:
        approved = runs.approve(
            run,
            by=request.user,
            request_token=posted["request_token"],
            reviewed_state=posted["reviewed_state"],
            request=request,
        )
    except ValidationError as error:  # the draft changed, or the daily email limit is reached
        return _refused(request, error, _to_review(slug, run_pk))
    if not approved:
        return _already_handled(request, slug, run_pk)
    _report_queued(request, run, _("Approved: the emails are queued."))
    return _to_review(slug, run_pk)


@login_required
@require_POST
def run_skip(request, slug, run_pk):
    _workspace, run = _load_run(request, slug, run_pk)
    if not runs.skip(run, by=request.user, request=request):
        return _already_handled(request, slug, run_pk)
    messages.success(request, _("Skipped: nothing will be sent for this period."))
    return redirect("digest_list", slug=slug)


def _confirm_send_now(request, workspace, digest):
    context = {
        "workspace": workspace,
        "digest": digest,
        "recipient_count": runs.subscribed_recipients(digest).count(),
        "send_token": uuid.uuid4(),
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/confirm_send_now.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def digest_send_now(request, slug, pk):
    """Confirmation page on GET; on POST sends what is new right now: freezes it and approves
    it in one step."""
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    if request.method == "GET":
        return _confirm_send_now(request, workspace, digest)
    posted = _posted(request, TokenForm)
    if posted is None:
        return redirect("digest_edit", slug=slug, pk=pk)
    try:
        run = runs.send_now(
            digest, by=request.user, request_token=posted["request_token"], request=request
        )
    except ValidationError as error:  # the daily email limit is reached
        return _refused(request, error, redirect("digest_edit", slug=slug, pk=pk))
    if run is None:
        messages.info(request, _("Nothing new to send."))
        return redirect("digest_edit", slug=slug, pk=pk)
    _report_queued(request, run, _("Sent: the emails are queued."))
    return _to_review(slug, run.pk)
