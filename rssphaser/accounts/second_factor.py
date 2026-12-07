"""The second-factor rule and the middleware that enforces it.

Administrators (``is_staff``) must have an authenticator app (TOTP); the instance switch
``InstanceSettings.require_second_factor`` asks the same of every user. Until they have one,
the only pages they can reach are the ones that set it up, sign-out and the probes.
"""

from allauth.mfa.models import Authenticator
from django.conf import settings
from django.http import HttpResponseRedirect
from django.urls import reverse
from django_htmx.http import HttpResponseClientRedirect

from rssphaser.core.models import InstanceSettings

SETUP_URL_NAME = "mfa_activate_totp"

# Everything not listed here, the admin and its login page included, leads to the setup page.
EXEMPT_URL_NAMES = (
    SETUP_URL_NAME,
    # allauth asks for the password again before it adds a second factor.
    "account_reauthenticate",
    # allauth shows the recovery codes right after activation.
    "mfa_view_recovery_codes",
    "mfa_download_recovery_codes",
    # allauth returns to its overview when it refuses activation (an unverified email
    # address); sending that back to the setup page would loop.
    "mfa_index",
    "account_logout",
    "healthz",
    "readyz",
    "robots_txt",
)


def needs_second_factor(user) -> bool:
    """True for a signed-in user who must have an authenticator app and has none."""
    if not user.is_authenticated:
        return False
    if not (user.is_staff or InstanceSettings.get().require_second_factor):
        return False
    return not _has_authenticator_app(user)


def _has_authenticator_app(user) -> bool:
    # Recovery codes alone do not count: they are the fallback for a lost app.
    return Authenticator.objects.filter(user_id=user.pk, type=Authenticator.Type.TOTP).exists()


class RequireSecondFactorMiddleware:
    """Sends users who need a second factor to its setup page until they have one."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Kept on the request so that later code can reuse the answer without new queries.
        request.needs_second_factor = needs_second_factor(request.user)
        if request.needs_second_factor and not _is_exempt(request.path):
            return _redirect_to_setup(request)
        return self.get_response(request)


def _is_exempt(path: str) -> bool:
    return path in _exempt_paths() or _is_static_file(path)


def _exempt_paths() -> set[str]:
    # Reversed on each use rather than cached: reverse() includes the current request's script
    # prefix, and only users who still need a second factor get this far.
    return {reverse(name) for name in EXEMPT_URL_NAMES}


def _is_static_file(path: str) -> bool:
    # A "/static/../admin/" spelling must not borrow the exemption.
    return path.startswith(settings.STATIC_URL) and ".." not in path.split("/")


def _redirect_to_setup(request):
    url = reverse(SETUP_URL_NAME)
    if request.htmx:
        # A plain redirect would be followed inside the swapped fragment; htmx loads the page.
        return HttpResponseClientRedirect(url)
    return HttpResponseRedirect(url)
