import logging

from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

from rssphaser.accounts.permissions import workspace_role_or_404
from rssphaser.accounts.services import ensure_personal_workspace

logger = logging.getLogger("rssphaser.core")

PLAIN = "text/plain; charset=utf-8"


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
    membership = workspace_role_or_404(request.user, slug)
    return render(request, "core/dashboard.html", {"workspace": membership.workspace})
