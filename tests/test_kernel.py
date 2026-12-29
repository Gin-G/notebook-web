"""The browser can run the notebook's cells and nothing else."""
import json
import socket
import subprocess
import time
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect

from app import kernel_proxy, session_manager
from app.kernel_proxy import build_execute_request
from app.session_manager import Session
from tests.conftest import start

ID = "7f3c1a52-5d0e-4b8e-9d56-0a1f8a7a9c11"


@pytest.mark.parametrize("text", [
    json.dumps({"run": 1, "id": ID, "code": "import os"}),
])
def test_code_from_the_browser_is_never_used(text):
    session = Session("s", "n", "n", "p", code_cells={1: "print('published')"})
    assert build_execute_request(session, text)["content"]["code"] == "print('published')"


@pytest.mark.parametrize("text", [
    json.dumps({"header": {"msg_type": "execute_request", "msg_id": ID},
                "content": {"code": "import os"}, "channel": "shell"}),
    json.dumps({"run": "import os", "id": ID}),
    json.dumps({"run": 0, "id": ID}),      # a markdown cell
    json.dumps({"run": 99, "id": ID}),
    json.dumps({"run": -1, "id": ID}),
    json.dumps({"run": True, "id": ID}),   # equal to 1 in Python
    json.dumps({"run": [1], "id": ID}),
    json.dumps({"run": 1, "id": "x"}),
    json.dumps({"run": 1, "id": None}),
    json.dumps({"run": 1}),
    json.dumps([1]),
    "null", "", "not json", "[" * 100_000,
])
def test_anything_else_is_ignored(text):
    session = Session("s", "n", "n", "p", code_cells={1: "print('published')"})
    assert build_execute_request(session, text) is None


@pytest.fixture
def running(gallery, cluster, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        cluster.jupyter_port = s.getsockname()[1]
    for module in (session_manager, kernel_proxy):
        monkeypatch.setattr(module, "JUPYTER_PORT", cluster.jupyter_port)
    browser = gallery()
    session_id = start(browser).json()["session_id"]
    for _ in range(300):
        status = browser.get(f"/api/sessions/{session_id}").json()["status"]
        if status == "running":
            return browser, session_id
        assert status != "error"
        time.sleep(0.1)
    pytest.fail("kernel didn't start")


def connect(browser, session_id, origin="http://testserver"):
    return browser.websocket_connect(f"/ws/kernel/{session_id}", headers={"Origin": origin})


def run(ws, cell):
    """Run a cell; return its text output and the final reply."""
    msg_id, output = str(uuid.uuid4()), ""
    ws.send_text(json.dumps({"run": cell, "id": msg_id}))
    while True:
        msg = ws.receive_json()
        if msg["parent_header"].get("msg_id") != msg_id:
            continue
        if msg["msg_type"] == "stream":
            output += msg["content"]["text"]
        if msg["msg_type"] == "execute_reply":
            return output, msg["content"]


def test_a_real_kernel_runs_only_the_published_cells(running, gallery):
    browser, session_id = running
    with connect(browser, session_id) as ws:
        # A hand-made Jupyter message must do nothing at all.
        ws.send_text(json.dumps({
            "header": {"msg_id": str(uuid.uuid4()), "msg_type": "execute_request", "session": "x",
                       "username": "x", "version": "5.3"},
            "parent_header": {}, "metadata": {}, "channel": "shell",
            "content": {"code": "raise SystemExit", "silent": False}}))
        output, reply = run(ws, 1)
        # Relative paths work, so it ran in the notebook's own folder; and it
        # was the first thing this kernel ever ran.
        assert output == "from the repo\n"
        assert reply["status"] == "ok" and reply["execution_count"] == 1

    # Nobody else can connect: another visitor, no cookie, or another site.
    other = gallery("203.0.113.2")
    start(other)
    for args in ((other, session_id), (gallery(), session_id),
                 (browser, session_id, "https://evil.example"), (browser, session_id, "")):
        with pytest.raises(WebSocketDisconnect):
            with connect(*args) as ws:
                ws.receive_json()


def test_the_browser_hears_about_a_crash(running):
    browser, session_id = running
    with connect(browser, session_id) as ws:
        ws.send_text(json.dumps({"run": 3, "id": ID}))
        while True:
            msg = ws.receive_json()
            if msg["msg_type"] == "status" and msg["content"]["execution_state"] == "restarting":
                break
    # What kernel.js does with that.
    subprocess.run(["node", "tests/kernel_client.test.cjs"], check=True)


def test_interrupt_stops_a_running_cell(running):
    browser, session_id = running
    with connect(browser, session_id) as ws:
        ws.send_text(json.dumps({"run": 2, "id": ID}))
        while ws.receive_json()["msg_type"] != "stream":
            pass
        assert browser.post(f"/api/sessions/{session_id}/interrupt").status_code == 200
        while True:
            msg = ws.receive_json()
            if msg["msg_type"] == "execute_reply":
                assert msg["content"]["ename"] == "KeyboardInterrupt"
                break
