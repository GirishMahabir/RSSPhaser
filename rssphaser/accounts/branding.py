"""A workspace's email logo: checking an upload, storing it, and the address emails use."""

import hashlib

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import gettext as _

from rssphaser.accounts.models import Workspace
from rssphaser.core.mail import absolute_url

LOGO_MAX_BYTES = 200 * 1024
# Only these two: SVG can carry scripts, and email clients cannot show it anyway.
LOGO_TYPES = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
# The public address carries this much of the hash: enough to change whenever the logo does.
HASH_LENGTH = 16


def read_logo(upload) -> tuple[bytes, str]:
    """The bytes and content type of an uploaded logo, or ValidationError.

    The type comes from the file's first bytes, never from its name or the browser's claim.
    """
    data = upload.read(LOGO_MAX_BYTES + 1)
    if len(data) > LOGO_MAX_BYTES:
        raise ValidationError(_("This logo is too large. The limit is 200 KB."))
    for signature, content_type in LOGO_TYPES.items():
        if data.startswith(signature):
            return data, content_type
    raise ValidationError(_("The logo must be a PNG or JPEG image."))


def set_logo(workspace: Workspace, data: bytes, content_type: str) -> None:
    _save_logo(workspace, data, content_type, hashlib.sha256(data).hexdigest())


def clear_logo(workspace: Workspace) -> None:
    _save_logo(workspace, None, "", "")


def _save_logo(workspace: Workspace, data: bytes | None, content_type: str, digest: str) -> None:
    workspace.logo = data
    workspace.logo_type = content_type
    workspace.logo_hash = digest
    workspace.save(update_fields=["logo", "logo_type", "logo_hash"])


def logo_url(workspace: Workspace) -> str | None:
    """The public address of the logo for emails, or None when there is none."""
    if not workspace.logo_hash:
        return None
    path = reverse("workspace_logo", args=[workspace.slug, workspace.logo_hash[:HASH_LENGTH]])
    return absolute_url(path)
