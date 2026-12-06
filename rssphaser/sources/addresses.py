"""Which IP addresses the server may fetch from: globally routable unicast addresses only."""

import ipaddress

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# IPv6 prefixes whose last 32 bits are an IPv4 address: NAT64 (RFC 6052 and RFC 8215), the
# IPv4-translated form (RFC 6145) and the deprecated IPv4-compatible form (RFC 4291).
# Python calls several of these global even when the IPv4 address inside is private.
_IPV4_IN_LAST_32_BITS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
    ipaddress.IPv6Network("::ffff:0:0:0/96"),
    ipaddress.IPv6Network("::/96"),
)


def parse_address(text: object) -> IPAddress | None:
    """The address in a resolver answer, without an IPv6 zone; None when it is not one."""
    if not isinstance(text, str):
        return None
    without_zone = text.split("%", 1)[0]
    try:
        return ipaddress.ip_address(without_zone)
    except ValueError:
        return None


def is_public_address(address: IPAddress) -> bool:
    """True for a globally routable unicast address, checking any IPv4 address it carries."""
    if not address.is_global or address.is_multicast:
        return False
    if address.version == 4:
        return True
    if address.is_site_local:  # deprecated by RFC 3879, yet Python calls it global
        return False
    for embedded in _embedded_ipv4_addresses(address):
        if not is_public_address(embedded):
            return False
    return True


def _embedded_ipv4_addresses(address: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses inside an IPv6 transition form (mapped, 6to4, Teredo, NAT64...)."""
    embedded = []
    if address.ipv4_mapped:
        embedded.append(address.ipv4_mapped)
    if address.sixtofour:
        embedded.append(address.sixtofour)
    if address.teredo:
        embedded.extend(address.teredo)  # the Teredo server and client addresses
    for prefix in _IPV4_IN_LAST_32_BITS:
        if address in prefix:
            embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return embedded
