"""Tests for the unbounded WebSocket receive check."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_websocket_receive_timeout as check

# The omni relay client pump as it shipped before the fix (routers/omni_relay.py:446).
PRE_FIX_OMNI_RELAY = """
async def client_to_upstream():
    while True:
        msg = await websocket.receive()
        if msg.get("type") == "websocket.disconnect":
            return
"""


def test_rejects_pre_fix_omni_relay_receive():
    found = check.findings(PRE_FIX_OMNI_RELAY, "backend/routers/omni_relay.py")

    assert [(f.line, f.call) for f in found] == [(4, "websocket.receive()")]


def test_rejects_every_receive_variant():
    source = """
async def handler(ws, request):
    await ws.receive_text()
    await ws.receive_bytes()
    await request.websocket.receive_json()
"""
    assert [f.line for f in check.findings(source, "r.py")] == [3, 4, 5]


def test_allows_wait_for_and_timeout_block():
    source = """
import asyncio

async def handler(websocket):
    msg = await asyncio.wait_for(websocket.receive(), timeout=WS_RECEIVE_TIMEOUT)
    async with asyncio.timeout(5):
        first = await websocket.receive_text()
    return msg, first
"""
    assert check.findings(source, "r.py") == []


def test_receive_after_timeout_block_is_still_rejected():
    source = """
import asyncio

async def handler(websocket):
    async with asyncio.timeout(5):
        await websocket.receive()
    await websocket.receive()
"""
    assert [f.line for f in check.findings(source, "r.py")] == [7]


@pytest.mark.slow  # Parses every router. The backend-websocket-receive-timeout check runs the same scan.
def test_current_routers_pass():
    assert check.collect_findings(Path(check.REPOSITORY_ROOT)) == []


def test_main_names_the_fix(tmp_path, capsys, monkeypatch):
    routers = tmp_path / "backend" / "routers"
    routers.mkdir(parents=True)
    (routers / "omni_relay.py").write_text(PRE_FIX_OMNI_RELAY, encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["check", "--root", str(tmp_path)])

    assert check.main() == 1
    err = capsys.readouterr().err
    assert "backend/routers/omni_relay.py:4" in err
    assert "asyncio.wait_for(websocket.receive(), timeout=WS_RECEIVE_TIMEOUT)" in err
