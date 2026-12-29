"""Runs a session's own cells and streams the results to the browser.

The browser never sends code. It sends {"run": <cell number>, "id": <uuid>};
the code comes from the session, and anything else is ignored.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import aiohttp
from fastapi import WebSocket, WebSocketDisconnect

from .session_manager import JUPYTER_PORT, Session

log = logging.getLogger(__name__)

MAX_REQUEST_CHARS = 200
MAX_OUTPUT_BYTES = 64 * 1024 * 1024  # one message; interactive plots are big


def build_execute_request(session: Session, text: str) -> Optional[dict]:
    """The Jupyter message for a browser request, or None if it isn't valid."""
    if len(text) > MAX_REQUEST_CHARS:
        return None
    try:
        request = json.loads(text)
        cell, msg_id = request["run"], str(uuid.UUID(request["id"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if type(cell) is not int or cell not in session.code_cells:
        return None
    return {
        "header": {
            "msg_id": msg_id,
            "msg_type": "execute_request",
            "session": session.session_id,
            "username": "visitor",
            "version": "5.3",
            "date": datetime.now(timezone.utc).isoformat(),
        },
        "parent_header": {},
        "metadata": {},
        "content": {
            "code": session.code_cells[cell],
            "silent": False,
            "store_history": True,
            "user_expressions": {},
            "allow_stdin": False,
            "stop_on_error": True,
        },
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
            message = build_execute_request(session, await websocket.receive_text())
            if message:
                touch()
                await kernel.send_str(json.dumps(message))

    async def kernel_to_browser(kernel) -> None:
        async for msg in kernel:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            touch()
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
