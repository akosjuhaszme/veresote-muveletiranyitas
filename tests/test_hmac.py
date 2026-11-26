import hashlib
import hmac

from app.zello.http_client import compute_api_mac


def test_api_mac_matches_reference() -> None:
    expected = hmac.new(b"secret-key", b"admin:tok123", hashlib.sha256).hexdigest()
    assert compute_api_mac("secret-key", "admin", "tok123") == expected


def test_api_mac_known_vector() -> None:
    # openssl: printf 'admin:rm7s6g1e3zfujs5fxzc095sw0dp04arl' | openssl dgst -sha256 -hmac 'k'
    mac = compute_api_mac("k", "admin", "rm7s6g1e3zfujs5fxzc095sw0dp04arl")
    assert mac == "7981b49fc8a4778b9a6b2e8adc48d5a15787443653ab64159d96494bb9730b42"
    assert len(mac) == 64 and mac == mac.lower()


def test_api_mac_trims_username() -> None:
    assert compute_api_mac("k", "  admin ", "t") == compute_api_mac("k", "admin", "t")
