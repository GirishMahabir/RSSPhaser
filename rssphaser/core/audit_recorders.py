"""Signal receivers that write audit entries for sign-in and account changes."""

from allauth.account import signals as allauth_signals
from django.contrib.auth import signals as auth_signals
from django.dispatch import receiver

from rssphaser.core.audit import AuditAction, record

# Keys under which the login forms put what the user typed into the login field.
LOGIN_CREDENTIAL_KEYS = ("username", "email")


@receiver(auth_signals.user_logged_in, dispatch_uid="audit_sign_in")
def record_sign_in(sender, request, user, **kwargs):
    record(AuditAction.SIGN_IN, request=request, actor=user)


@receiver(auth_signals.user_logged_out, dispatch_uid="audit_sign_out")
def record_sign_out(sender, request, user, **kwargs):
    # user is None when the session had already expired.
    record(AuditAction.SIGN_OUT, request=request, actor=user)


@receiver(auth_signals.user_login_failed, dispatch_uid="audit_sign_in_failed")
def record_sign_in_failed(sender, credentials, request=None, **kwargs):
    # Only the login value is kept, never the password that came with it.
    attempted_login = next((credentials[k] for k in LOGIN_CREDENTIAL_KEYS if k in credentials), "")
    record(AuditAction.SIGN_IN_FAILED, request=request, target=str(attempted_login))


@receiver(allauth_signals.password_changed, dispatch_uid="audit_password_changed")
def record_password_changed(sender, request, user, **kwargs):
    record(AuditAction.PASSWORD_CHANGED, request=request, actor=user)


@receiver(allauth_signals.password_reset, dispatch_uid="audit_password_reset")
def record_password_reset(sender, request, user, **kwargs):
    record(AuditAction.PASSWORD_RESET, request=request, actor=user)


@receiver(allauth_signals.email_changed, dispatch_uid="audit_email_changed")
def record_email_changed(sender, request, user, **kwargs):
    record(AuditAction.EMAIL_CHANGED, request=request, actor=user)
