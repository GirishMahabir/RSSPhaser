from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from rssphaser.accounts.permissions import workspace_role_or_404

PLAIN = "text/plain; charset=utf-8"


@require_GET
def healthz(request):
    return HttpResponse("ok", content_type=PLAIN)


@require_GET
def readyz(request):
    try:
        connection.ensure_connection()
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Exception:  # noqa: BLE001 - details must never reach the response
        pending = True
    if pending:
        return HttpResponse("not ready", status=503, content_type=PLAIN)
    return HttpResponse("ready", content_type=PLAIN)


@require_GET
def robots_txt(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type=PLAIN)


def home(request):
    if not request.user.is_authenticated:
        return redirect("account_login")
    return redirect("workspace_dashboard", slug=request.user.personal_workspace.slug)


@login_required
def workspace_dashboard(request, slug):
    membership = workspace_role_or_404(request.user, slug)
    return render(request, "core/dashboard.html", {"workspace": membership.workspace})
