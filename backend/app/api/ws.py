"""WebSocket endpoint streaming real pipeline progress."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..database import session_scope
from ..models import Transcription
from ..schemas import to_summary
from ..services.ai.jobs import ai_topic

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])


@router.websocket("/ws/transcriptions/{transcription_id}")
async def transcription_progress(websocket: WebSocket, transcription_id: str) -> None:
    app = websocket.app
    try:
        with session_scope(app.state.session_factory) as db:
            record = db.get(Transcription, transcription_id)
            if record is None:
                await websocket.close(code=4404)
                return
            initial = {"type": "progress", "transcription": to_summary(record).model_dump()}
    except Exception:
        logger.exception("WebSocket : lecture initiale impossible", extra={"id": transcription_id})
        await websocket.close(code=1011)
        return

    await websocket.accept()
    await _forward(websocket, transcription_id, transcription_id, initial)


@router.websocket("/ws/transcriptions/{transcription_id}/ai")
async def ai_progress(websocket: WebSocket, transcription_id: str) -> None:
    """Generation progress and chat answers. The client reads the state by HTTP on "ready"."""
    with session_scope(websocket.app.state.session_factory) as db:
        known = db.get(Transcription, transcription_id) is not None
    if not known:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    await _forward(websocket, transcription_id, ai_topic(transcription_id), {"type": "ready"})


async def _forward(
    websocket: WebSocket, transcription_id: str, topic: str, first: dict[str, Any]
) -> None:
    broker = websocket.app.state.broker
    subscriber = broker.subscribe(topic)
    try:
        await websocket.send_json(first)
        while True:
            try:
                payload = await asyncio.wait_for(subscriber.queue.get(), timeout=20.0)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping"})
                continue
            await websocket.send_json(payload)
            if payload.get("type") == "deleted":
                await websocket.close(code=4404)
                return
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("WebSocket fermé", extra={"id": transcription_id}, exc_info=True)
    finally:
        broker.unsubscribe(topic, subscriber)
