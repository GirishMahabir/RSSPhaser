"""The second factor: who must have one, how the rule is enforced, and how it is used."""

import io
import re

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import SECRET_SESSION_KEY
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.core.management import CommandError, call_command
from django.test import RequestFactory
from django.urls import reverse

from rssphaser.accounts.invitations import invite_user
from rssphaser.accounts.models import User
from rssphaser.accounts.second_factor import needs_second_factor
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry, InstanceSettings

PASSWORD = "a-long-test-password-1"
HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def staff(db):
    return User.objects.create_user("sam", "sam@example.org", PASSWORD, is_staff=True)


@pytest.fixture
def member(db):
    return User.objects.create_user("mia", "mia@example.org", PASSWORD)


@pytest.fixture
def required_for_everyone(db):
    instance = InstanceSettings.get()
    instance.require_second_factor = True
    instance.save()


def setup_url():
    return reverse("mfa_activate_totp")


def inbox_url(user):
    return reverse("inbox", args=[user.personal_workspace.slug])


def sign_in_with_password(client, username):
    return client.post(reverse("account_login"), {"login": username, "password": PASSWORD})


def confirm_password(client, response):
    """Answer allauth's "confirm your password" step and return where it sends us next."""
    assert response["Location"].startswith(reverse("account_reauthenticate"))
    return client.post(response["Location"], {"password": PASSWORD})


def assert_sent_to_setup(response, path=""):
    assert response.status_code == 302, (path, response.status_code)
    assert response["Location"] == setup_url(), path


def assert_sent_to_enter_code(response, path=""):
    assert response.status_code == 302, (path, response.status_code)
    assert response["Location"] == reverse("mfa_reauthenticate"), path


def request_for(user):
    """A request from a fresh session of ``user``: no second factor passed in it yet."""
    request = RequestFactory().get("/")
    request.user = user
    request.session = SessionStore()
    return request


def is_signed_in(client, user):
    return client.session.get("_auth_user_id") == str(user.pk)


def entries(action):
    return list(AuditEntry.objects.filter(action=action))


# --- the rule ---


def test_needs_second_factor_rule(staff, member, totp_for):
    assert not needs_second_factor(request_for(AnonymousUser()))
    assert needs_second_factor(request_for(staff))
    assert not needs_second_factor(request_for(member))
    totp_for(staff)
    # Having the app is not enough: the session must have passed it.
    assert needs_second_factor(request_for(staff))


def test_recovery_codes_alone_do_not_count(staff):
    RecoveryCodes.activate(staff)
    assert needs_second_factor(request_for(staff))


def test_rule_reads_only_what_it_needs(staff, member, django_assert_num_queries):
    InstanceSettings.get()
    with django_assert_num_queries(1):  # staff: the authenticator lookup, no instance settings
        needs_second_factor(request_for(staff))
    with django_assert_num_queries(1):  # members: the instance switch, which is off
        needs_second_factor(request_for(member))


# --- enforcement ---


def test_staff_without_totp_cannot_reach_admin_or_pages(client, staff):
    client.force_login(staff)
    pages = [
        "/",
        "/admin/",
        "/admin/accounts/user/",
        "/admin/login/",
        "/admin/logout/",
        inbox_url(staff),
        reverse("account_email"),
        reverse("account_change_password"),
        reverse("mfa_index"),
        reverse("mfa_view_recovery_codes"),
        reverse("mfa_reauthenticate"),
    ]
    for page in pages:
        assert_sent_to_setup(client.get(page), page)
        assert_sent_to_setup(client.head(page), page)
        assert_sent_to_setup(client.post(page), page)

    htmx = client.get(inbox_url(staff), **HTMX)
    assert htmx.status_code in (200, 204)
    assert htmx["HX-Redirect"] == setup_url()

    client.post(reverse("account_logout"))
    assert "_auth_user_id" not in client.session


def test_other_spellings_of_a_page_are_sent_to_setup_too(client, staff):
    client.force_login(staff)
    for page in [
        "/admin",
        "/ADMIN/",
        "/admin/accounts/user",
        "/healthz/",
        "/static/../admin/",
        f"{setup_url()}../../../../admin/",
        "/no-such-page/",
    ]:
        assert_sent_to_setup(client.get(page), page)


def test_setup_sign_out_and_probes_stay_reachable(client, staff):
    client.force_login(staff)
    for page in [
        reverse("account_reauthenticate"),
        reverse("account_logout"),
        "/healthz",
        "/readyz",
        "/robots.txt",
        "/static/css/app.css",
    ]:
        response = client.get(page)
        assert response.get("Location") != setup_url(), page
    # The setup page asks for the password first, and does not send the user back to itself.
    assert client.get(setup_url())["Location"].startswith(reverse("account_reauthenticate"))


def test_unverified_email_does_not_block_setting_up_the_app(client, staff):
    EmailAddress.objects.create(user=staff, email=staff.email, verified=False, primary=True)
    sign_in_with_password(client, "sam")
    confirm_password(client, client.get(setup_url()))
    assert client.get(setup_url()).status_code == 200


def test_member_without_totp_allowed_by_default(client, member):
    client.force_login(member)
    response = client.get(inbox_url(member))
    assert response.status_code == 200
    assert not needs_second_factor(response.wsgi_request)


def test_instance_switch_requires_it_for_everyone(
    client, member, required_for_everyone, totp_for, pass_second_factor
):
    client.force_login(member)
    assert_sent_to_setup(client.get(inbox_url(member)))

    totp_for(member)
    pass_second_factor(client, member)
    assert client.get(inbox_url(member)).status_code == 200


# --- setting up, using and removing the second factor ---


# Transactional: allauth announces the new app on commit, and that must happen inside the
# request, as it does in production, for the session to count as having passed the app.
@pytest.mark.django_db(transaction=True)
def test_staff_sets_up_totp_then_reaches_the_admin(client, staff, totp_code):
    response = sign_in_with_password(client, "sam")
    assert_sent_to_setup(client.get(response["Location"]))

    response = confirm_password(client, client.get(setup_url()))
    assert response["Location"] == setup_url()
    page = client.get(setup_url())
    assert page.status_code == 200
    assert "issuer=RSSPhaser" in page.context["totp_url"]

    secret = client.session[SECRET_SESSION_KEY]
    response = client.post(setup_url(), {"code": totp_code(secret)})
    assert response["Location"] == reverse("mfa_view_recovery_codes")
    codes_page = client.get(response["Location"])
    assert codes_page.status_code == 200
    assert len(codes_page.context["unused_codes"]) == 10
    assert client.get("/admin/").status_code == 200

    added = entries(AuditAction.SECOND_FACTOR_ADDED)
    assert {entry.detail["type"] for entry in added} == {"totp", "recovery_codes"}
    assert {entry.actor for entry in added} == {staff}


def test_totp_setup_page_has_no_inline_script_or_style(client, staff):
    sign_in_with_password(client, "sam")
    confirm_password(client, client.get(setup_url()))
    html = client.get(setup_url()).content.decode()

    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert "<style" not in html and not re.search(r"\sstyle=", html)
    # The QR code is an image from a data: URI (allowed by img-src), and the secret is also
    # printed for typing in by hand.
    assert re.search(r'<img src="data:image/svg\+xml;base64,[A-Za-z0-9+/=]+"', html)
    assert client.session[SECRET_SESSION_KEY] in html


def test_sign_in_with_totp_code(client, staff, totp_for, totp_code):
    secret = totp_for(staff)
    response = sign_in_with_password(client, "sam")
    assert response["Location"] == reverse("mfa_authenticate")
    assert not is_signed_in(client, staff)

    refused = client.post(reverse("mfa_authenticate"), {"code": "000000"})
    assert refused.status_code == 200 and not is_signed_in(client, staff)

    response = client.post(reverse("mfa_authenticate"), {"code": totp_code(secret)})
    assert response.status_code == 302 and is_signed_in(client, staff)
    assert client.get("/admin/").status_code == 200


def test_admin_sign_in_asks_for_the_code_before_the_admin(client, staff, totp_for, totp_code):
    secret = totp_for(staff)
    admin_login = client.get("/admin/")["Location"]
    login_url = client.get(admin_login)["Location"]  # allauth's sign-in, keeping ?next=/admin/
    response = client.post(login_url, {"login": "sam", "password": PASSWORD})
    assert response["Location"] == reverse("mfa_authenticate")
    assert client.get("/admin/").status_code == 302 and not is_signed_in(client, staff)

    response = client.post(reverse("mfa_authenticate"), {"code": totp_code(secret)})
    assert response["Location"] == "/admin/"


def test_recovery_code_signs_in_once(client, staff, totp_for):
    totp_for(staff)
    code = RecoveryCodes.activate(staff).get_unused_codes()[0]

    sign_in_with_password(client, "sam")
    response = client.post(reverse("mfa_authenticate"), {"code": code})
    assert response.status_code == 302 and is_signed_in(client, staff)
    [used] = entries(AuditAction.RECOVERY_CODES_USED)
    assert used.actor == staff

    client.post(reverse("account_logout"))
    sign_in_with_password(client, "sam")
    response = client.post(reverse("mfa_authenticate"), {"code": code})
    assert response.status_code == 200 and not is_signed_in(client, staff)


def test_totp_sign_in_is_not_recorded_as_recovery_code_use(client, staff, totp_for, totp_code):
    secret = totp_for(staff)
    sign_in_with_password(client, "sam")
    client.post(reverse("mfa_authenticate"), {"code": totp_code(secret)})
    assert is_signed_in(client, staff)
    assert entries(AuditAction.RECOVERY_CODES_USED) == []


def test_removing_totp_puts_staff_back_under_the_rule(client, staff, totp_for, pass_second_factor):
    totp_for(staff)
    RecoveryCodes.activate(staff)
    client.force_login(staff)
    pass_second_factor(client, staff)
    assert client.get("/admin/").status_code == 200

    # Entering the code a moment ago also counts as confirming who they are.
    response = client.post(reverse("mfa_deactivate_totp"))
    assert response["Location"] == reverse("mfa_index")
    assert not Authenticator.objects.filter(user=staff).exists()
    assert_sent_to_setup(client.get("/admin/"))

    removed = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert {entry.detail["type"] for entry in removed} == {"totp", "recovery_codes"}
    assert {entry.actor for entry in removed} == {staff}


def test_admin_never_shows_a_second_factor_secret(admin_client, staff, totp_for):
    secret = totp_for(staff)
    codes = RecoveryCodes.activate(staff).get_unused_codes()
    for authenticator in Authenticator.objects.filter(user=staff):
        page = admin_client.get(reverse("admin:mfa_authenticator_change", args=[authenticator.pk]))
        html = page.content.decode()
        assert page.status_code == 200
        assert secret not in html
        assert not any(code in html for code in codes)
    assert admin_client.get(reverse("admin:mfa_authenticator_add")).status_code == 403


# --- the session must have passed the second factor (ruling P5) ---


def test_password_only_session_must_enter_a_code_once_the_app_exists(
    client, staff, totp_for, totp_code
):
    sign_in_with_password(client, "sam")
    assert_sent_to_setup(client.get("/admin/"))
    secret = totp_for(staff)  # set up from another device

    for page in ["/admin/", inbox_url(staff), setup_url(), reverse("account_reauthenticate")]:
        assert_sent_to_enter_code(client.get(page), page)
    htmx = client.get(inbox_url(staff), **HTMX)
    assert htmx["HX-Redirect"] == reverse("mfa_reauthenticate")

    refused = client.post(reverse("mfa_reauthenticate"), {"code": "000000"})
    assert refused.status_code == 200
    assert_sent_to_enter_code(client.get("/admin/"))

    response = client.post(reverse("mfa_reauthenticate"), {"code": totp_code(secret)})
    assert response.status_code == 302
    assert client.get("/admin/").status_code == 200


def test_a_wrong_code_is_recorded_without_the_code(client, staff, totp_for):
    sign_in_with_password(client, "sam")
    totp_for(staff)  # set up from another device, so this session must enter a code

    client.post(reverse("mfa_reauthenticate"), {"code": "123456"})

    [entry] = AuditEntry.objects.filter(action=AuditAction.SECOND_FACTOR_FAILED)
    assert (entry.actor, entry.target) == (staff, "")
    assert entry.detail == {"type": "totp"}
    assert "123456" not in repr(vars(entry))


def test_a_wrong_code_at_sign_in_is_recorded(client, staff, totp_for):
    totp_for(staff)
    sign_in_with_password(client, "sam")  # now stops at the code page

    client.post(reverse("mfa_authenticate"), {"code": "123456"})

    assert AuditEntry.objects.filter(action=AuditAction.SECOND_FACTOR_FAILED, actor=staff).exists()


def test_the_health_page_waits_for_the_second_factor(client, staff, totp_for):
    # The page is not part of admin.site.urls, so the rule has to cover it on its own.
    sign_in_with_password(client, "sam")
    assert_sent_to_setup(client.get("/admin/health/"), "/admin/health/")

    totp_for(staff)  # set up from another device
    assert_sent_to_enter_code(client.get("/admin/health/"), "/admin/health/")


def test_unproven_session_cannot_reach_recovery_codes_with_the_password(client, staff, totp_for):
    totp_for(staff)
    RecoveryCodes.activate(staff)
    client.force_login(staff)
    for page in [
        reverse("mfa_view_recovery_codes"),
        reverse("mfa_download_recovery_codes"),
        reverse("mfa_index"),
        reverse("mfa_deactivate_totp"),
        reverse("account_reauthenticate"),
    ]:
        assert_sent_to_enter_code(client.get(page), page)


def test_a_recovery_code_also_lets_the_session_through(client, staff, totp_for):
    totp_for(staff)
    code = RecoveryCodes.activate(staff).get_unused_codes()[0]
    client.force_login(staff)
    client.post(reverse("mfa_reauthenticate"), {"code": code})
    assert client.get("/admin/").status_code == 200


def test_a_code_from_a_removed_app_no_longer_counts(client, staff, totp_for, pass_second_factor):
    totp_for(staff)
    client.force_login(staff)
    pass_second_factor(client, staff)
    assert client.get("/admin/").status_code == 200

    Authenticator.objects.filter(user=staff).delete()
    totp_for(staff)  # a new app, set up elsewhere
    assert_sent_to_enter_code(client.get("/admin/"))


# --- addresses supplied by an administrator are verified (ruling P6) ---


def test_invited_staff_user_can_set_up_totp(client, db, totp_code):
    boss = User.objects.create_superuser("boss", "boss@example.org", PASSWORD)
    user = invite_user(username="ivy", email="ivy@example.org", invited_by=boss).user
    assert EmailAddress.objects.filter(
        user=user, email="ivy@example.org", verified=True, primary=True
    ).exists()
    user.is_staff = True
    user.set_password(PASSWORD)
    user.save()

    sign_in_with_password(client, "ivy")
    confirm_password(client, client.get(setup_url()))
    assert client.get(setup_url()).status_code == 200
    secret = client.session[SECRET_SESSION_KEY]
    response = client.post(setup_url(), {"code": totp_code(secret)})
    assert response["Location"] == reverse("mfa_view_recovery_codes")
    assert Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists()


def test_bootstrap_admin_address_is_verified(db, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "root")
    monkeypatch.setenv("ADMIN_EMAIL", "root@example.org")
    monkeypatch.setenv("ADMIN_PASSWORD", "bootstrap-password-1")
    call_command("bootstrap_admin")
    admin_user = User.objects.get(username="root")
    [address] = EmailAddress.objects.filter(user=admin_user)
    assert (address.email, address.verified, address.primary) == ("root@example.org", True, True)


def test_bootstrap_admin_without_an_address_stores_none(db, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "root")
    monkeypatch.setenv("ADMIN_PASSWORD", "bootstrap-password-1")
    call_command("bootstrap_admin")
    assert not EmailAddress.objects.exists()


# --- deleting a second factor in the admin is audited ---


def test_admin_deleting_an_authenticator_is_recorded(admin_client, admin_user, staff, totp_for):
    totp_for(staff)
    totp = Authenticator.objects.get(user=staff)
    response = admin_client.post(
        reverse("admin:mfa_authenticator_delete", args=[totp.pk]), {"post": "yes"}
    )
    assert response.status_code == 302
    assert not Authenticator.objects.filter(user=staff).exists()
    [removed] = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert (removed.actor, removed.target) == (admin_user, "sam")
    assert removed.detail == {"type": "totp"}


def test_admin_bulk_deleting_authenticators_is_recorded(admin_client, admin_user, staff, member):
    RecoveryCodes.activate(staff)
    RecoveryCodes.activate(member)
    chosen = Authenticator.objects.filter(user__in=[staff, member])
    response = admin_client.post(
        reverse("admin:mfa_authenticator_changelist"),
        {
            "action": "delete_selected",
            "_selected_action": [str(pk) for pk in chosen.values_list("pk", flat=True)],
            "post": "yes",
        },
    )
    assert response.status_code == 302
    removed = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert sorted(entry.target for entry in removed) == ["mia", "sam"]
    assert {entry.actor for entry in removed} == {admin_user}


# --- a lone administrator who lost the app is reset from the server's shell ---


def test_reset_second_factor_command_removes_every_factor_and_records_it(staff, totp_for):
    totp_for(staff)
    RecoveryCodes.activate(staff)
    out = io.StringIO()

    call_command("reset_second_factor", "sam", stdout=out)

    assert not Authenticator.objects.filter(user=staff).exists()
    removed = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert {(entry.target, entry.detail["type"]) for entry in removed} == {
        ("sam", "totp"),
        ("sam", "recovery_codes"),
    }
    assert {entry.detail["via"] for entry in removed} == {"reset_second_factor command"}
    assert "sam" in out.getvalue()


def test_reset_second_factor_command_leaves_other_users_alone(staff, member, totp_for):
    totp_for(staff)
    totp_for(member)
    call_command("reset_second_factor", "sam", stdout=io.StringIO())
    assert Authenticator.objects.filter(user=member).exists()


def test_reset_second_factor_command_finds_the_user_in_any_case(staff, totp_for):
    totp_for(staff)
    call_command("reset_second_factor", "SAM", stdout=io.StringIO())
    assert not Authenticator.objects.filter(user=staff).exists()


def test_reset_second_factor_command_refuses_an_unknown_user(db):
    with pytest.raises(CommandError, match="No user"):
        call_command("reset_second_factor", "nobody")


def test_reset_second_factor_command_says_when_there_is_nothing_to_reset(staff):
    out = io.StringIO()
    call_command("reset_second_factor", "sam", stdout=out)
    assert "no second factor" in out.getvalue()
    assert not entries(AuditAction.SECOND_FACTOR_REMOVED)


# --- an administrator's reset of a lost app also ends its recovery codes ---


def test_admin_reset_ends_the_old_recovery_codes(
    client, admin_client, admin_user, staff, totp_for, totp_code
):
    totp_for(staff)
    old_code = RecoveryCodes.activate(staff).get_unused_codes()[0]
    totp = Authenticator.objects.get(user=staff, type=Authenticator.Type.TOTP)
    admin_client.post(reverse("admin:mfa_authenticator_delete", args=[totp.pk]), {"post": "yes"})

    assert not Authenticator.objects.filter(user=staff).exists()
    removed = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert {entry.detail["type"] for entry in removed} == {"totp", "recovery_codes"}
    assert {(entry.actor, entry.target) for entry in removed} == {(admin_user, "sam")}

    totp_for(staff)  # the user sets up a new app
    sign_in_with_password(client, "sam")
    refused = client.post(reverse("mfa_authenticate"), {"code": old_code})
    assert refused.status_code == 200 and not is_signed_in(client, staff)


def test_admin_bulk_reset_ends_the_old_recovery_codes(admin_client, staff, member, totp_for):
    for user in (staff, member):
        totp_for(user)
        RecoveryCodes.activate(user)
    apps = Authenticator.objects.filter(user__in=[staff, member], type=Authenticator.Type.TOTP)
    admin_client.post(
        reverse("admin:mfa_authenticator_changelist"),
        {
            "action": "delete_selected",
            "_selected_action": [str(pk) for pk in apps.values_list("pk", flat=True)],
            "post": "yes",
        },
    )
    assert not Authenticator.objects.filter(user__in=[staff, member]).exists()
    removed = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert sorted((entry.target, entry.detail["type"]) for entry in removed) == [
        ("mia", "recovery_codes"),
        ("mia", "totp"),
        ("sam", "recovery_codes"),
        ("sam", "totp"),
    ]


def test_session_passed_with_an_old_recovery_code_must_enter_a_new_code(
    client, admin_client, staff, totp_for
):
    totp_for(staff)
    old_code = RecoveryCodes.activate(staff).get_unused_codes()[0]
    client.force_login(staff)
    client.post(reverse("mfa_reauthenticate"), {"code": old_code})
    assert client.get("/admin/").status_code == 200

    totp = Authenticator.objects.get(user=staff, type=Authenticator.Type.TOTP)
    admin_client.post(reverse("admin:mfa_authenticator_delete", args=[totp.pk]), {"post": "yes"})
    totp_for(staff)  # a new app, set up elsewhere
    assert_sent_to_enter_code(client.get("/admin/"))


def test_admin_deleting_only_recovery_codes_records_one_removal(admin_client, staff):
    RecoveryCodes.activate(staff)
    codes = Authenticator.objects.get(user=staff)
    admin_client.post(reverse("admin:mfa_authenticator_delete", args=[codes.pk]), {"post": "yes"})
    [removed] = entries(AuditAction.SECOND_FACTOR_REMOVED)
    assert removed.detail == {"type": "recovery_codes"}
