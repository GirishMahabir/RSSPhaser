from types import SimpleNamespace

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from rssphaser.accounts.emails import reset_password_key_url
from rssphaser.core.mail import absolute_url
from rssphaser.core.net import client_ip


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return False

    def get_client_ip(self, request):
        # One rule for the whole site: allauth's rate limits and session list see the same
        # address as the audit log and the throttles (rssphaser.core.net).
        ip = client_ip(request)
        if not ip:
            raise PermissionDenied("Unable to determine the client address")
        return ip

    # allauth builds these two links from the request's Host header; emailed links must not.
    def get_reset_password_from_key_url(self, key):
        return reset_password_key_url(key)

    def get_email_confirmation_url(self, request, emailconfirmation):
        return absolute_url(reverse("account_confirm_email", args=[emailconfirmation.key]))

    def send_mail(self, template_prefix, email, context):
        # allauth's templates print the site name and domain, which it takes from the Host
        # header; the configured address is used instead. Our context wins over allauth's.
        site = SimpleNamespace(name="RSSPhaser", domain=settings.PUBLIC_HOST)
        super().send_mail(template_prefix, email, {**context, "current_site": site})
