"""Workspace branding: logo validation, the branding page and the public logo."""

import hashlib
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from rssphaser.accounts import branding
from rssphaser.accounts.models import User, WorkspaceMember

PNG = b"\x89PNG\r\n\x1a\n" + b"png-body"
JPEG = b"\xff\xd8\xff" + b"jpeg-body"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
GIF = b"GIF89a" + b"gif-body"


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


def branding_url(workspace):
    return reverse("workspace_branding", args=[workspace.slug])


def upload(data, name="logo.png"):
    return SimpleUploadedFile(name, data)


def test_png_and_jpeg_accepted():
    assert branding.read_logo(upload(PNG)) == (PNG, "image/png")
    assert branding.read_logo(upload(JPEG, "logo.jpg")) == (JPEG, "image/jpeg")


@pytest.mark.parametrize("data", [SVG, GIF, b""])
def test_svg_gif_and_oversized_refused(data):
    # The name says .png; only the signature counts.
    with pytest.raises(ValidationError):
        branding.read_logo(upload(data))


def test_oversized_logo_refused_after_reading_one_byte_past_the_limit():
    too_big = PNG + b"x" * branding.LOGO_MAX_BYTES
    with pytest.raises(ValidationError):
        branding.read_logo(upload(too_big))
    at_limit = PNG + b"x" * (branding.LOGO_MAX_BYTES - len(PNG))
    assert branding.read_logo(upload(at_limit))[0] == at_limit


def test_read_logo_reads_at_most_one_byte_past_the_limit():
    class Spy(BytesIO):
        sizes = []

        def read(self, size=-1):
            self.sizes.append(size)
            return super().read(size)

    branding.read_logo(Spy(PNG))
    assert Spy.sizes == [branding.LOGO_MAX_BYTES + 1]


def test_logo_served_publicly_only_with_current_hash(client, workspace):
    branding.set_logo(workspace, PNG, "image/png")
    workspace.refresh_from_db()
    digest = hashlib.sha256(PNG).hexdigest()
    assert workspace.logo_hash == digest
    url = branding.logo_url(workspace)
    assert url.endswith(f"/logo/{workspace.slug}/{digest[:16]}")

    response = client.get(reverse("workspace_logo", args=[workspace.slug, digest[:16]]))
    assert response.status_code == 200
    assert response.content == PNG
    assert response["Content-Type"] == "image/png"
    assert response["Cache-Control"] == "public, max-age=31536000, immutable"
    assert response["X-Content-Type-Options"] == "nosniff"

    stale = client.get(reverse("workspace_logo", args=[workspace.slug, "0" * 16]))
    assert stale.status_code == 404


def test_logo_url_is_none_without_a_logo_and_cleared_logo_is_gone(client, workspace):
    assert branding.logo_url(workspace) is None
    branding.set_logo(workspace, PNG, "image/png")
    old_hash = workspace.logo_hash[:16]
    branding.clear_logo(workspace)
    workspace.refresh_from_db()
    assert branding.logo_url(workspace) is None
    assert client.get(reverse("workspace_logo", args=[workspace.slug, old_hash])).status_code == 404


@pytest.mark.usefixtures("digests_on")
def test_branding_page_owner_only(client, owner, workspace):
    client.force_login(owner)
    assert client.get(branding_url(workspace)).status_code == 200

    outsider = User.objects.create_user("bob")
    client.force_login(outsider)
    assert client.get(branding_url(workspace)).status_code == 404

    WorkspaceMember.objects.create(workspace=workspace, user=outsider, role="member")
    assert client.get(branding_url(workspace)).status_code == 404

    WorkspaceMember.objects.filter(user=outsider).update(role="admin")
    assert client.get(branding_url(workspace)).status_code == 200

    client.logout()
    assert client.get(branding_url(workspace)).status_code == 302  # to the sign-in page


def test_branding_page_is_off_while_digests_are_off(client, owner, workspace):
    client.force_login(owner)
    assert client.get(branding_url(workspace)).status_code == 404


@pytest.mark.usefixtures("digests_on")
def test_branding_saved_with_logo_upload_and_removal(client, owner, workspace):
    client.force_login(owner)
    response = client.post(
        branding_url(workspace),
        {
            "brand_name": "Acme News",
            "accent_color": "#112233",
            "email_footer": "Sent by Acme.",
            "logo": upload(PNG),
        },
    )
    assert response.status_code == 302
    workspace.refresh_from_db()
    assert workspace.brand_name == "Acme News"
    assert workspace.accent_color == "#112233"
    assert workspace.email_footer == "Sent by Acme."
    assert bytes(workspace.logo) == PNG and workspace.logo_type == "image/png"

    client.post(
        branding_url(workspace),
        {"brand_name": "Acme News", "accent_color": "#112233", "remove_logo": "on"},
    )
    workspace.refresh_from_db()
    assert workspace.logo is None and workspace.logo_hash == ""


@pytest.mark.usefixtures("digests_on")
def test_bad_logo_keeps_everything_unsaved(client, owner, workspace):
    client.force_login(owner)
    response = client.post(
        branding_url(workspace),
        {"brand_name": "Acme", "accent_color": "#112233", "logo": upload(SVG)},
    )
    assert response.status_code == 200
    workspace.refresh_from_db()
    assert workspace.brand_name == "" and workspace.logo is None


@pytest.mark.usefixtures("digests_on")
@pytest.mark.parametrize("color", ["red", "#12345", "#gggggg", "112233", ""])
def test_accent_color_validated(client, owner, workspace, color):
    client.force_login(owner)
    response = client.post(branding_url(workspace), {"brand_name": "X", "accent_color": color})
    assert response.status_code == 200
    workspace.refresh_from_db()
    assert workspace.accent_color == "#b4441c"


@pytest.mark.usefixtures("digests_on")
def test_settings_page_links_to_branding_for_owners_and_admins_only(client, owner, workspace):
    client.force_login(owner)
    page = client.get(reverse("account_settings")).content.decode()
    assert f'href="{branding_url(workspace)}"' in page

    member = User.objects.create_user("carol")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    client.force_login(member)
    page = client.get(reverse("account_settings")).content.decode()
    assert branding_url(workspace) not in page
