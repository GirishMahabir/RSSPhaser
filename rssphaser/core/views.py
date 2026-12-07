import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.core import starter
from rssphaser.core.dashboard import dashboard_counts
from rssphaser.sources.models import Subscription

logger = logging.getLogger("rssphaser.core")

PLAIN = "text/plain; charset=utf-8"
# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "overview"


@require_safe
def healthz(request):
    return HttpResponse("ok", content_type=PLAIN)


@require_safe
def readyz(request):
    try:
        connection.ensure_connection()
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Exception as exc:  # noqa: BLE001 - details must never reach the response
        logger.warning("Readiness check failed: %s", type(exc).__name__)
        pending = True
    if pending:
        return HttpResponse("not ready", status=503, content_type=PLAIN)
    return HttpResponse("ready", content_type=PLAIN)


@require_safe
def robots_txt(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type=PLAIN)


def home(request):
    if not request.user.is_authenticated:
        return redirect("account_login")
    workspace = ensure_personal_workspace(request.user)
    return redirect("workspace_dashboard", slug=workspace.slug)


@login_required
def workspace_dashboard(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    context = {
        "workspace": workspace,
        "counts": dashboard_counts(workspace, request.user),
        "nav_section": NAV_SECTION,
    }
    return render(request, "core/dashboard.html", context)


def _describe_starter_result(result: starter.StarterResult) -> str:
    text = _("Added %(sources)d sources and %(keywords)d keywords.") % {
        "sources": result.sources,
        "keywords": result.keywords,
    }
    if result.skipped_for_quota:
        skipped = _("%(count)d skipped because a limit was reached.")
        return f"{text} {skipped % {'count': result.skipped_for_quota}}"
    return text


@login_required
@require_POST
def starter_pack_apply(request, slug):
    """Add the starter sources and keywords, but only to a workspace that has no sources yet."""
    workspace = member_workspace_or_404(request.user, slug)
    if Subscription.objects.filter(workspace=workspace).exists():
        messages.info(request, _("This workspace already has sources."))
        return redirect("workspace_dashboard", slug=slug)
    try:
        pack = starter.load_starter_pack(starter.default_pack_path())
        result = starter.apply_starter_pack(workspace, pack)
    except starter.StarterPackError as error:
        messages.error(request, str(error))
        return redirect("workspace_dashboard", slug=slug)
    messages.success(request, _describe_starter_result(result))
    return redirect("workspace_dashboard", slug=slug)
