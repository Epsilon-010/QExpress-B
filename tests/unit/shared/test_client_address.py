import pytest

from app.shared.infrastructure.http.client import normalize_address


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("203.0.113.5", "203.0.113.5"),
        ("::ffff:203.0.113.5", "203.0.113.5"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
        ("testclient", "testclient"),
        ("x" * 300, "x" * 64),
    ],
)
def test_every_client_has_one_bounded_address(host: str, expected: str) -> None:
    assert normalize_address(host) == expected
