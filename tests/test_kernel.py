"""The browser can run the notebook's cells and nothing else."""
import json
import subprocess
import time
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect

from app import kernel_proxy
from app.kernel_proxy import build_request
from app.session_manager import Session
from tests.conftest import start

ID = "7f3c1a52-5d0e-4b8e-9d56-0a1f8a7a9c11"


@pytest.mark.parametrize("text", [
    json.dumps({"run": 1, "id": ID, "code": "import os"}),
])
def test_code_from_the_browser_is_never_used(text):
    session = Session("s", "n", "n", "p", code_cells={1: "print('published')"})
    assert build_request(session, text)["content"]["code"] == "print('published')"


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
    assert build_request(session, text) is None


@pytest.mark.parametrize("kind, change, sent", [
    ("IntSliderModel", {"value": 7}, {"value": 7}),
    ("FloatSliderModel", {"value": 0.5}, {"value": 0.5}),
    ("FloatRangeSliderModel", {"value": [1, 2.5]}, {"value": [1, 2.5]}),
    ("CheckboxModel", {"value": True}, {"value": True}),
    ("DropdownModel", {"value": 2}, {"index": 2}),
    ("SelectMultipleModel", {"value": [0, 2]}, {"index": [0, 2]}),
    ("ButtonModel", {"click": True}, None),
])
def test_controls_send_a_value_or_a_click(kind, change, sent):
    session = Session("s", "n", "n", "p", widgets={"c1": kind})
    message = build_request(session, json.dumps({"widget": "c1", "id": ID, **change}))
    assert message["header"]["msg_type"] == "comm_msg" and message["content"]["comm_id"] == "c1"
    assert message["content"]["data"] == (
        {"method": "update", "state": sent, "buffer_paths": []} if sent
        else {"method": "custom", "content": {"event": "click"}})


@pytest.mark.parametrize("request_", [
    {"widget": "other", "value": 1},           # not one the notebook made
    {"widget": ["int"], "value": 1},
    {"widget": "int", "value": "1"},
    {"widget": "int", "value": True},
    {"widget": "int", "value": 1.5},
    {"widget": "int", "value": {"a": 1}},
    {"widget": "int", "click": True},
    {"widget": "int"},
    {"widget": "int", "state": {"max": 10**9}},
    {"widget": "float", "value": float("nan")},
    {"widget": "float", "value": float("inf")},
    {"widget": "range", "value": [1]},
    {"widget": "range", "value": [1, "2"]},
    {"widget": "many", "value": [0, "1"]},
    {"widget": "text", "value": "__import__('os')"},
    {"widget": "button", "value": 1},
    {"widget": "button", "click": "yes"},
    {"widget": "int", "value": 1, "id": "x"},
])
def test_controls_accept_nothing_else(request_):
    session = Session("s", "n", "n", "p", code_cells={1: "print()"}, widgets={
        "int": "IntSliderModel", "float": "FloatSliderModel", "range": "IntRangeSliderModel",
        "many": "SelectMultipleModel", "text": "TextModel", "button": "ButtonModel"})
    assert build_request(session, json.dumps({"id": ID, **request_})) is None


def test_only_ipywidgets_controls_are_remembered(monkeypatch):
    def opened(comm_id, module="@jupyter-widgets/controls", target="jupyter.widget"):
        return json.dumps({"header": {"msg_type": "comm_open"}, "content": {
            "comm_id": comm_id, "target_name": target,
            "data": {"state": {"_model_name": "IntSliderModel", "_model_module": module}}}})
    session = Session("s", "n", "n", "p")
    for text in (opened("a", module="evil"), opened("b", target="other"), '"comm_open"', '{"comm_open"',
                 json.dumps({"header": {"msg_type": "stream"}, "content": {"text": opened("c")}})):
        kernel_proxy.note_widgets(session, text)
    assert session.widgets == {}
    monkeypatch.setattr(kernel_proxy, "MAX_WIDGETS", 2)
    for name in "abc":
        kernel_proxy.note_widgets(session, opened(name))
    assert list(session.widgets) == ["b", "c"]


@pytest.fixture
def running(gallery, kernels):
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


def test_a_control_runs_the_code_behind_it(running):
    browser, session_id = running
    with connect(browser, session_id) as ws:
        ws.send_text(json.dumps({"run": 4, "id": str(uuid.uuid4())}))
        slider = None
        while True:
            msg = ws.receive_json()
            if msg["msg_type"] == "comm_open" and msg["content"]["data"]["state"]["_model_name"] == "IntSliderModel":
                slider = msg["content"]["comm_id"]
            if msg["msg_type"] == "execute_reply":
                assert msg["content"]["status"] == "ok"
                break
    # Still known after reconnecting. Out of range: ipywidgets stops it at the end.
    with connect(browser, session_id) as ws:
        for value, squared in ((6, "36"), (999, "100")):
            msg_id = str(uuid.uuid4())
            ws.send_text(json.dumps({"widget": slider, "id": msg_id, "value": value}))
            while True:
                msg = ws.receive_json()
                if msg["parent_header"].get("msg_id") == msg_id and msg["msg_type"] == "stream":
                    assert msg["content"]["text"].strip() == squared
                    break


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
