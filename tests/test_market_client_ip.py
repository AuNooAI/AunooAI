"""The per-IP form limits use the address nginx saw, not one the client wrote."""
from starlette.requests import Request

from app.services.market_inquiry import client_ip


def _request(headers, client=("127.0.0.1", 5000)):
    return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
                    "client": client})


def test_spoofed_forwarded_for_is_ignored():
    # nginx appends the real address to whatever the client sent.
    req = _request([("X-Forwarded-For", "1.2.3.4, 203.0.113.9"), ("X-Real-IP", "203.0.113.9")])
    assert client_ip(req) == "203.0.113.9"


def test_falls_back_to_socket_address():
    assert client_ip(_request([])) == "127.0.0.1"


def test_forwarded_for_alone_is_not_trusted():
    assert client_ip(_request([("X-Forwarded-For", "1.2.3.4")])) == "127.0.0.1"
