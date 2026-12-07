"""The second-factor rule and the middleware that enforces it.

Administrators (``is_staff``) must pass an authenticator app (TOTP) in every session; the
instance switch ``InstanceSettings.require_second_factor`` asks the same of every user. A user
without the app is sent to set it up; a session that has not entered a code from it (signed in
before the app existed, or the app was set up on another device) is sent to enter one. Until
then the only pages they can reach are the ones of that step, sign-out and the probes.
"""

from allauth.account.authentication import get_authentication_records

# allauth has no public way to add a record; this is what its own sign-in stage calls.
from allauth.account.internal.flows.login import record_authentication
from allauth.mfa import signals as mfa_signals
from allauth.mfa.models import Authenticator
from django.conf import settings
from django.dispatch import receiver
from django.http import HttpResponseRedirect
from django.urls import reverse
from django_htmx.http import HttpResponseClientRedirect

from rssphaser.core.models import InstanceSettings

SET_UP = "mfa_activate_totp"
ENTER_CODE = "mfa_reauthenticate"

# Reachable whatever step is missing.
ALWAYS_EXEMPT = ("account_logout", "healthz", "readyz", "robots_txt")

# The pages each step needs. Everything else, the admin and its login page included, leads to
# the step's page. The recovery codes are not here: a session that has not passed the app
# must not reach them with the password alone.
STEP_EXEMPT = {
    # allauth asks for the password again before it adds a second factor.
    SET_UP: (SET_UP, "account_reauthenticate"),
    ENTER_CODE: (ENTER_CODE,),
}


def missing_step(request) -> str | None:
    """The URL name of the second-factor step this request's session still has to go through,
    or None when it may go anywhere."""
    user = request.user
    if not user.is_authenticated or not _rule_applies(user):
        return None
    authenticators = _authenticator_types(user)
    if Authenticator.Type.TOTP not in authenticators.values():
        return SET_UP
    if not _session_passed(request, user, authenticators.keys()):
        return ENTER_CODE
    return None


def needs_second_factor(request) -> bool:
    return missing_step(request) is not None


def _rule_applies(user) -> bool:
    return user.is_staff or InstanceSettings.get().require_second_factor


def _authenticator_types(user) -> dict:
    """The user's authenticators, id to type, in one query."""
    return dict(Authenticator.objects.filter(user_id=user.pk).values_list("id", "type"))


def _session_passed(request, user, authenticator_ids) -> bool:
    # Only a code from an authenticator the user still has counts: after an app is removed
    # and another set up elsewhere, this session must show it holds the new one.
    return any(
        record.get("method") == "mfa" and record.get("id") in authenticator_ids
        for record in get_authentication_records(request, user)
    )


@receiver(mfa_signals.authenticator_added, dispatch_uid="second_factor_passed_on_activation")
def count_activation_as_passed(sender, request, user, authenticator, **kwargs):
    """Activation takes a valid code from the new app, so this session has just passed it;
    recording that spares the user a second code on the next page."""
    if authenticator.type == Authenticator.Type.TOTP:
        record_authentication(
            request, user, "mfa", id=authenticator.pk, type=str(authenticator.type)
        )


class RequireSecondFactorMiddleware:
    """Sends sessions that still owe a second-factor step to that step's page."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        step = missing_step(request)
        # Kept on the request so that later code can reuse the answer without new queries.
        request.needs_second_factor = step is not None
        if step and not _is_exempt(request.path, step):
            return _redirect(request, reverse(step))
        return self.get_response(request)


def _is_exempt(path: str, step: str) -> bool:
    return path in _exempt_paths(step) or _is_static_file(path)


def _exempt_paths(step: str) -> set[str]:
    # Reversed on each use rather than cached: reverse() includes the current request's script
    # prefix, and only sessions that still owe a step get this far.
    return {reverse(name) for name in (*ALWAYS_EXEMPT, *STEP_EXEMPT[step])}


def _is_static_file(path: str) -> bool:
    # A "/static/../admin/" spelling must not borrow the exemption.
    return path.startswith(settings.STATIC_URL) and ".." not in path.split("/")


def _redirect(request, url: str):
    if request.htmx:
        # A plain redirect would be followed inside the swapped fragment; htmx loads the page.
        return HttpResponseClientRedirect(url)
    return HttpResponseRedirect(url)
