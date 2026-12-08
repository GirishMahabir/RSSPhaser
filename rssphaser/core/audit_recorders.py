"""Signal receivers that write audit entries for sign-in, account changes and second factors."""

import logging
from functools import wraps

from allauth.account import signals as allauth_signals
from allauth.mfa import signals as mfa_signals
from allauth.mfa.models import Authenticator
from django.contrib.auth import signals as auth_signals
from django.dispatch import receiver

from rssphaser.accounts.models import User, fold
from rssphaser.core.audit import AuditAction, record, second_factor_detail

logger = logging.getLogger(__name__)

# Keys under which the login forms put what the user typed into the login field.
LOGIN_CREDENTIAL_KEYS = ("username", "email")


def never_break_the_request(recorder):
    """Django sends these signals with send(), so an error here would become a 500 on sign-in
    or sign-out. Auditing is best effort: log the failure and carry on."""

    @wraps(recorder)
    def guarded(*args, **kwargs):
        try:
            recorder(*args, **kwargs)
        except Exception:
            logger.exception("Could not write the audit entry for %s", recorder.__name__)

    return guarded


@receiver(auth_signals.user_logged_in, dispatch_uid="audit_sign_in")
@never_break_the_request
def record_sign_in(sender, request, user, **kwargs):
    record(AuditAction.SIGN_IN, request=request, actor=user)


@receiver(auth_signals.user_logged_out, dispatch_uid="audit_sign_out")
@never_break_the_request
def record_sign_out(sender, request, user, **kwargs):
    # user is None when the session had already expired.
    record(AuditAction.SIGN_OUT, request=request, actor=user)


@receiver(auth_signals.user_login_failed, dispatch_uid="audit_sign_in_failed")
@never_break_the_request
def record_sign_in_failed(sender, credentials, request=None, **kwargs):
    record(
        AuditAction.SIGN_IN_FAILED,
        request=request,
        target=_existing_account_name(credentials),
    )


@receiver(allauth_signals.password_changed, dispatch_uid="audit_password_changed")
@never_break_the_request
def record_password_changed(sender, request, user, **kwargs):
    record(AuditAction.PASSWORD_CHANGED, request=request, actor=user)


@receiver(allauth_signals.password_reset, dispatch_uid="audit_password_reset")
@never_break_the_request
def record_password_reset(sender, request, user, **kwargs):
    record(AuditAction.PASSWORD_RESET, request=request, actor=user)


@receiver(allauth_signals.email_changed, dispatch_uid="audit_email_changed")
@never_break_the_request
def record_email_changed(sender, request, user, **kwargs):
    record(AuditAction.EMAIL_CHANGED, request=request, actor=user)


@receiver(mfa_signals.authenticator_added, dispatch_uid="audit_second_factor_added")
@never_break_the_request
def record_second_factor_added(sender, request, user, authenticator, **kwargs):
    # The user may still be signing in, so request.user is not always them yet.
    record(
        AuditAction.SECOND_FACTOR_ADDED,
        request=request,
        actor=user,
        detail=second_factor_detail(authenticator),
    )


@receiver(mfa_signals.authenticator_removed, dispatch_uid="audit_second_factor_removed")
@never_break_the_request
def record_second_factor_removed(sender, request, user, authenticator, **kwargs):
    record(
        AuditAction.SECOND_FACTOR_REMOVED,
        request=request,
        actor=user,
        detail=second_factor_detail(authenticator),
    )


@receiver(mfa_signals.authenticator_used, dispatch_uid="audit_recovery_code_used")
@never_break_the_request
def record_recovery_code_used(sender, request, user, authenticator, **kwargs):
    # An app code is an ordinary sign-in, already recorded; a recovery code means a lost app.
    if authenticator.type == Authenticator.Type.RECOVERY_CODES:
        record(AuditAction.RECOVERY_CODES_USED, request=request, actor=user)


@receiver(mfa_signals.authentication_failed, dispatch_uid="audit_second_factor_failed")
@never_break_the_request
def record_second_factor_failed(sender, request, user, authenticator, **kwargs):
    # The wrong code itself is never stored, only which kind of second factor was tried.
    record(
        AuditAction.SECOND_FACTOR_FAILED,
        request=request,
        actor=user,
        detail=second_factor_detail(authenticator),
    )


def _existing_account_name(credentials: dict) -> str:
    """The username the submitted login names, or "" when it names no account.

    A login that matches nothing may be a password typed into the wrong box, so it is dropped.
    """
    login = ""
    for field in LOGIN_CREDENTIAL_KEYS:
        if field in credentials:
            login = credentials[field]
            break
    key = fold(str(login))
    account = User.objects.filter(username_key=key).first()
    if account is None:
        account = User.objects.filter(email_key=key).first()
    return account.username if account else ""
