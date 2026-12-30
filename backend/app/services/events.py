"""In-process pub/sub used by WebSocket progress updates."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=asyncio.Queue)


class EventBroker:
    """Thread-safe bridge between pipeline threads and asyncio WebSockets."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[_Subscriber]] = defaultdict(set)
        self._lock = threading.Lock()

    def subscribe(self, transcription_id: str) -> _Subscriber:
        loop = asyncio.get_running_loop()
        subscriber = _Subscriber(loop=loop)
        with self._lock:
            self._subscribers[transcription_id].add(subscriber)
        return subscriber

    def unsubscribe(self, transcription_id: str, subscriber: _Subscriber) -> None:
        with self._lock:
            subscribers = self._subscribers.get(transcription_id)
            if not subscribers:
                return
            subscribers.discard(subscriber)
            if not subscribers:
                self._subscribers.pop(transcription_id, None)

    def publish(self, transcription_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers.get(transcription_id, ()))
        for subscriber in subscribers:
            if subscriber.loop.is_closed():
                continue
            try:
                subscriber.loop.call_soon_threadsafe(subscriber.queue.put_nowait, payload)
            except RuntimeError:  # pragma: no cover - loop shut down between checks
                logger.debug("WebSocket fermé pendant une notification")
