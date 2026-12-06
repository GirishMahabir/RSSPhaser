"""The address policy: only globally routable unicast addresses may be fetched from."""

import ipaddress

import pytest

from rssphaser.sources.addresses import is_public_address, parse_address

NON_PUBLIC = [
    "127.0.0.1",
    "10.1.2.3",
    "172.16.0.5",
    "192.168.1.1",
    "169.254.169.254",  # cloud metadata
    "100.64.0.1",  # carrier-grade NAT
    "0.0.0.0",  # noqa: S104 (an address to refuse, not one to bind)
    "::1",
    "fd00::1",
    "fe80::1",
    "224.0.0.1",  # multicast
    "ff0e::1",  # global-scope multicast, which Python calls global
    "fec0::1",  # deprecated site-local, which Python calls global
    "::ffff:127.0.0.1",  # IPv4-mapped
    "64:ff9b::a00:1",  # NAT64 form of 10.0.0.1, which Python calls global
    "64:ff9b:1::a00:1",  # local-use NAT64 form of 10.0.0.1
    "::ffff:0:a00:1",  # IPv4-translated (SIIT) form of 10.0.0.1, which Python calls global
    "::7f00:1",  # IPv4-compatible form of 127.0.0.1, which Python calls global
    "2002:a00:1::1",  # 6to4 form of 10.0.0.1
    "2001:0:4136:e378:8000:63bf:3fff:fdd2",  # Teredo
]

PUBLIC = [
    "93.184.216.34",
    "2606:4700::1111",
    "::ffff:93.184.216.34",  # IPv4-mapped public address
    "64:ff9b::5db8:d822",  # NAT64 form of 93.184.216.34
]


@pytest.mark.parametrize("address", NON_PUBLIC)
def test_refuses_non_public_addresses(address):
    assert not is_public_address(ipaddress.ip_address(address))


@pytest.mark.parametrize("address", PUBLIC)
def test_accepts_public_addresses(address):
    assert is_public_address(ipaddress.ip_address(address))


def test_parse_address_drops_the_ipv6_zone():
    assert parse_address("fe80::1%eth0") == ipaddress.ip_address("fe80::1")


@pytest.mark.parametrize("answer", ["", "not-an-address", "10.0.0.1.5", None, 2130706433])
def test_parse_address_refuses_what_is_not_an_address(answer):
    assert parse_address(answer) is None
