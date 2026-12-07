from urllib.parse import urlsplit


def masked_url(url: str) -> str:
    """The address without credentials, and with the query string replaced by ``?…``."""
    if not url:
        return ""
    parts = urlsplit(url)
    host_and_port = parts.netloc.rpartition("@")[2]
    masked = f"{parts.scheme}://{host_and_port}{parts.path}"
    if parts.query:
        masked += "?…"
    return masked
