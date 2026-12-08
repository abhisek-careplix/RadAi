"""The signed-in CarePlix account (forwarded by the web proxy from Google IAP) is who acts, not a typed name."""
from app.main import signed_in


def test_signed_in_header_is_trimmed_and_capped():
    assert signed_in("  dr.rao@careplix.com ") == "dr.rao@careplix.com"
    assert signed_in("") == ""
    assert len(signed_in("x" * 500)) == 120
