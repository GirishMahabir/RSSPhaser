from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from rssphaser.accounts.forms import ProfileForm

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
