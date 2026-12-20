"""S-13: the container's token server shares a network with dlad, so dlad
refuses every connection whose peer address is listed in DLAD_BLOCKED_PEERS."""

from __future__ import annotations

import asyncio
import ipaddress

import pytest

from app import config, security
from tests.test_compose import COMPOSE, parse_yaml

POT_IP = "203.0.113.7"


def _call(client: tuple[str, int] | None, kind: str = "http") -> list[dict]:
    """Run SecurityMiddleware over a valid GET and return the sent messages."""
    reached: list[bool] = []

    async def app(scope, receive, send) -> None:
        reached.append(True)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "websocket.connect" if kind == "websocket" else "http.request"}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": kind,
        "method": "GET",
        "path": "/api/settings",
        "headers": [(b"host", b"127.0.0.1:8765")],
        "client": client,
    }
    asyncio.run(security.SecurityMiddleware(app)(scope, receive, send))
    if reached:
        sent.append({"reached_app": True})
    return sent


@pytest.fixture
def blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DLAD_BLOCKED_PEERS", POT_IP)
    config.reset_config_cache()


def test_no_blocked_peers_by_default() -> None:
    assert config.get_config().blocked_peers == ()
    assert {"reached_app": True} in _call((POT_IP, 40000))


@pytest.mark.usefixtures("blocked")
@pytest.mark.parametrize("host", [POT_IP, f"::ffff:{POT_IP}"])
def test_blocked_peer_is_refused_before_the_app(host: str) -> None:
    sent = _call((host, 40000))
    assert {"reached_app": True} not in sent
    assert sent[0]["status"] == 403


@pytest.mark.usefixtures("blocked")
def test_blocked_peer_websocket_is_closed() -> None:
    sent = _call((POT_IP, 40000), kind="websocket")
    assert sent == [{"type": "websocket.close", "code": 1008}]


@pytest.mark.usefixtures("blocked")
@pytest.mark.parametrize("client", [("10.89.0.1", 40000), ("127.0.0.1", 1), None])
def test_other_peers_pass(client: tuple[str, int] | None) -> None:
    assert {"reached_app": True} in _call(client)


def test_invalid_blocked_peer_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DLAD_BLOCKED_PEERS", "pot")
    config.reset_config_cache()
    with pytest.raises(ValueError, match="DLAD_BLOCKED_PEERS"):
        config.get_config()


def test_compose_blocks_the_pot_address() -> None:
    """Checked live on rootless Podman 6.2.1 (2026-12-20): pot gets no answer
    from dlad on any address; the published port and dlad -> pot:4416 work."""
    doc = parse_yaml(COMPOSE.read_text(encoding="utf-8"))
    dlad, pot = doc["services"]["dlad"], doc["services"]["pot"]
    shared = set(dlad["networks"]) & set(pot["networks"])
    assert len(shared) == 1, shared
    net = shared.pop()
    pot_ip = pot["networks"][net]["ipv4_address"]
    assert dlad["environment"]["DLAD_BLOCKED_PEERS"] == pot_ip
    ipam = doc["networks"][net]["ipam"]["config"][0]
    ip = ipaddress.ip_address(pot_ip)
    assert ip in ipaddress.ip_network(ipam["subnet"])
    # Otherwise dlad, started first, can get pot's address (seen live).
    assert ip not in ipaddress.ip_network(ipam["ip_range"])
