from rssphaser.core.hashing import sha256_hex


def test_sha256_hex():
    expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_hex("abc") == expected


def test_sha256_hex_accepts_a_lone_surrogate():
    assert sha256_hex("a\ud800") == sha256_hex("a?")
