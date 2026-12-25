import pytest

from agentforge.sandbox.proxy import Refused, check_addresses, check_target

ALLOWED = frozenset({"pypi.org", "127.0.0.1"})


def test_allowed_host() -> None:
    assert check_target(b"CONNECT PyPI.org.:443 HTTP/1.1\r\n\r\n", ALLOWED) == "pypi.org"


@pytest.mark.parametrize(
    "line",
    [
        b"GET http://pypi.org/ HTTP/1.1",
        b"CONNECT pypi.org:80 HTTP/1.1",
        b"CONNECT pypi.org HTTP/1.1",
        b"CONNECT evil.pypi.org:443 HTTP/1.1",
        b"CONNECT 127.0.0.1:443 HTTP/1.1",
        b"CONNECT [::1]:443 HTTP/1.1",
        b"\xff\xfe",
        b"",
    ],
)
def test_other_requests_are_refused(line: bytes) -> None:
    with pytest.raises(Refused):
        check_target(line + b"\r\n\r\n", ALLOWED)


@pytest.mark.parametrize(
    "address", ["10.0.0.1", "127.0.0.1", "169.254.169.254", "172.17.0.1", "192.168.1.1", "::1"]
)
def test_private_addresses_are_refused(address: str) -> None:
    with pytest.raises(Refused):
        check_addresses(["151.101.0.223", address])
