"""Storage housekeeping for abandoned uploads and orphaned work directories."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..config import Settings
from ..models import Transcription

logger = logging.getLogger(__name__)


def _is_old(path: Path, cutoff: float) -> bool:
    try:
        return path.stat().st_mtime < cutoff
    except OSError:
        return False


def cleanup_storage(settings: Settings, session_factory: Any) -> dict[str, int]:
    assert settings.media_dir is not None
    cutoff = time.time() - settings.temp_retention_hours * 3600
    removed_tmp = 0
    removed_orphans = 0

    tmp_dir = settings.media_dir / ".tmp"
    if tmp_dir.exists():
        for item in tmp_dir.iterdir():
            if _is_old(item, cutoff):
                try:
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink(missing_ok=True)
                    removed_tmp += 1
                except OSError:
                    logger.warning("Nettoyage temporaire impossible", extra={"path": str(item)})

    with session_factory() as db:
        known_ids = set(db.scalars(select(Transcription.id)).all())

    jobs_dir = settings.media_dir / "transcriptions"
    if jobs_dir.exists():
        for directory in jobs_dir.iterdir():
            if not directory.is_dir() or directory.name in known_ids:
                continue
            if _is_old(directory, cutoff):
                shutil.rmtree(directory, ignore_errors=True)
                removed_orphans += 1

    if removed_tmp or removed_orphans:
        logger.info(
            "Nettoyage du stockage terminé",
            extra={"temp": removed_tmp, "orphans": removed_orphans},
        )
    return {"temp": removed_tmp, "orphans": removed_orphans}


async def cleanup_loop(settings: Settings, session_factory: Any) -> None:
    while True:
        try:
            await asyncio.to_thread(cleanup_storage, settings, session_factory)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Erreur pendant le nettoyage périodique")
        await asyncio.sleep(3600)
