"""Facts about the network side of a request."""

from ipaddress import ip_address

from django.conf import settings


def client_ip(request) -> str | None:
    """The address of the client that made ``request``.

    Behind a trusted proxy the right-most ``X-Forwarded-For`` entry is the one the proxy
    appended; everything to its left was supplied by the client and can be forged.
    """
    if request is None:
        return None
    remote_addr = request.META.get("REMOTE_ADDR")
    if not settings.TRUST_PROXY_HEADERS:
        return remote_addr
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    last_entry = forwarded.rsplit(",", 1)[-1].strip()
    return last_entry if _is_address(last_entry) else remote_addr


def _is_address(text: str) -> bool:
    try:
        ip_address(text)
    except ValueError:
        return False
    return True
