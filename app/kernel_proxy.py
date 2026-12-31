"""Runs a session's own cells and streams the results to the browser.

The browser never sends code. It sends one of these, and anything else is ignored:

    {"run": <cell number>, "id": <uuid>}               the code comes from the session
    {"widget": <comm id>, "id": <uuid>, "value": ...}  a control the notebook made, moved
    {"widget": <comm id>, "id": <uuid>, "click": true} its button, clicked
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from datetime import datetime, timezone
from typing import Callable, Dict, Optional, Tuple

import aiohttp
from fastapi import WebSocket, WebSocketDisconnect

from .session_manager import JUPYTER_PORT, Session

log = logging.getLogger(__name__)

MAX_REQUEST_CHARS = 1000
MAX_OUTPUT_BYTES = 64 * 1024 * 1024  # one message; interactive plots are big
MAX_WIDGETS = 5000  # remembered per session


def _whole(value) -> bool:
    return type(value) is int  # not isinstance: True is an int


def _number(value) -> bool:
    return _whole(value) or (type(value) is float and math.isfinite(value))


def _pair(of) -> Callable[[object], bool]:
    return lambda value: type(value) is list and len(value) == 2 and all(map(of, value))


# What a visitor may do with each kind of control: (what changes, what it can
# be). Text is left out on purpose, since a notebook might run or look up
# whatever is typed. Limits such as a slider's ends are checked by ipywidgets.
WIDGETS: Dict[str, Tuple[str, Callable[[object], bool]]] = {
    **dict.fromkeys(["IntSliderModel", "IntTextModel", "BoundedIntTextModel", "PlayModel"], ("value", _whole)),
    **dict.fromkeys(["FloatSliderModel", "FloatLogSliderModel", "FloatTextModel", "BoundedFloatTextModel"],
                    ("value", _number)),
    **dict.fromkeys(["CheckboxModel", "ToggleButtonModel"], ("value", lambda v: type(v) is bool)),
    **dict.fromkeys(["DropdownModel", "RadioButtonsModel", "SelectModel", "SelectionSliderModel",
                     "ToggleButtonsModel"], ("index", _whole)),
    "IntRangeSliderModel": ("value", _pair(_whole)),
    "FloatRangeSliderModel": ("value", _pair(_number)),
    "SelectionRangeSliderModel": ("index", _pair(_whole)),
    "SelectMultipleModel": ("index", lambda v: type(v) is list and all(map(_whole, v))),
}


def note_widgets(session: Session, text: str) -> None:
    """Remember the control a kernel message makes, if it does."""
    if '"comm_open"' not in text:  # don't parse every plot
        return
    try:
        message = json.loads(text)
        content = message["content"]
        if message["header"]["msg_type"] != "comm_open" or content["target_name"] != "jupyter.widget":
            return
        state = content["data"]["state"]
        if state.get("_model_module") == "@jupyter-widgets/controls":
            session.widgets[content["comm_id"]] = state["_model_name"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return
    if len(session.widgets) > MAX_WIDGETS:
        session.widgets.pop(next(iter(session.widgets)))


def _widget_change(kind: Optional[str], request: dict) -> Optional[dict]:
    if kind == "ButtonModel" and request.get("click") is True:
        return {"method": "custom", "content": {"event": "click"}}
    if kind in WIDGETS and "value" in request:
        key, valid = WIDGETS[kind]
        if valid(request["value"]):
            return {"method": "update", "state": {key: request["value"]}, "buffer_paths": []}
    return None


def build_request(session: Session, text: str) -> Optional[dict]:
    """The Jupyter message for a browser request, or None if it isn't valid."""
    if len(text) > MAX_REQUEST_CHARS:
        return None
    try:
        request = json.loads(text)
        msg_id = str(uuid.UUID(request["id"]))
        if "widget" in request:
            comm_id = request["widget"]
            data = _widget_change(session.widgets.get(comm_id), request)
            if not data:
                return None
            msg_type, content = "comm_msg", {"comm_id": comm_id, "data": data}
        else:
            cell = request["run"]
            if not _whole(cell) or cell not in session.code_cells:
                return None
            msg_type, content = "execute_request", {
                "code": session.code_cells[cell],
                "silent": False,
                "store_history": True,
                "user_expressions": {},
                "allow_stdin": False,
                "stop_on_error": True,
            }
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    return {
        "header": {
            "msg_id": msg_id,
            "msg_type": msg_type,
            "session": session.session_id,
            "username": "visitor",
            "version": "5.3",
            "date": datetime.now(timezone.utc).isoformat(),
        },
        "parent_header": {},
        "metadata": {},
        "content": content,
        "channel": "shell",
    }


async def proxy_kernel_websocket(websocket: WebSocket, session: Session) -> None:
    url = (f"ws://{session.pod_ip}:{JUPYTER_PORT}/api/kernels/{session.kernel_id}/channels"
           f"?session_id={session.session_id}")
    await websocket.accept()

    def touch() -> None:
        session.last_activity = datetime.now(timezone.utc)

    async def browser_to_kernel(kernel) -> None:
        while True:
            message = build_request(session, await websocket.receive_text())
            if message:
                touch()
                await kernel.send_str(json.dumps(message))

    async def kernel_to_browser(kernel) -> None:
        async for msg in kernel:
            if msg.type == aiohttp.WSMsgType.BINARY:
                continue  # from controls that carry files or images, which the page can't show
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            touch()
            note_widgets(session, msg.data)
            await websocket.send_text(msg.data)

    try:
        async with aiohttp.ClientSession(headers=session.auth_headers) as http:
            async with http.ws_connect(url, heartbeat=30, max_msg_size=MAX_OUTPUT_BYTES) as kernel:
                tasks = {asyncio.create_task(browser_to_kernel(kernel)),
                         asyncio.create_task(kernel_to_browser(kernel))}
                # Either side closing ends both.
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    task.result()
    except (WebSocketDisconnect, KeyError):
        return  # browser left (KeyError: it sent a binary frame)
    except Exception as e:
        log.warning("Kernel proxy for pod %s ended: %r", session.pod_name, e)
    try:
        await websocket.close(code=1011, reason="Kernel connection closed")
    except RuntimeError:
        pass  # already closed
