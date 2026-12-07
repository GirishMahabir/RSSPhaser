from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from rssphaser.accounts.export import export_json
from rssphaser.accounts.forms import ProfileForm
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.throttle import DATA_EXPORT, throttled

# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "account"


@login_required
@require_GET
def account_settings(request):
    return render(request, "accounts/settings.html", {"nav_section": NAV_SECTION})


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Profile saved."))
        return redirect("profile")
    return render(request, "accounts/profile.html", {"form": form, "nav_section": NAV_SECTION})


@login_required
@require_GET
@throttled(*DATA_EXPORT)
@never_cache
def export_data(request):
    response = HttpResponse(export_json(request.user), content_type="application/json")
    filename = f"rssphaser-export-{request.user.get_username()}.json"
    response["Content-Disposition"] = content_disposition_header(True, filename)
    record(AuditAction.DATA_EXPORTED, request=request)
    return response
