"""Lightweight in-memory pub/sub event bus for Server-Sent Events (SSE)."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

_subscribers: set[asyncio.Queue[str]] = set()
_loop: asyncio.AbstractEventLoop | None = None


def set_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Register the main FastAPI event loop for cross-thread publishing."""
    global _loop
    _loop = loop


def _dispatch_to_subscribers(payload: str) -> None:
    for queue in list(_subscribers):
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass


def publish(event_type: str, data: dict[str, Any] | None = None) -> None:
    """Broadcast a JSON event to all connected SSE clients (thread-safe)."""
    if not _subscribers:
        return
    payload = json.dumps({"type": event_type, **(data or {})})

    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if _loop is not None and _loop.is_running():
        if running_loop is _loop:
            _dispatch_to_subscribers(payload)
        else:
            _loop.call_soon_threadsafe(_dispatch_to_subscribers, payload)
    elif running_loop is not None:
        _dispatch_to_subscribers(payload)


@asynccontextmanager
async def subscribe() -> AsyncIterator[asyncio.Queue[str]]:
    """Register a client queue and remove it cleanly on disconnect."""
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=64)
    _subscribers.add(queue)
    try:
        yield queue
    finally:
        _subscribers.discard(queue)
