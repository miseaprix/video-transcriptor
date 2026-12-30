"""Structured logging setup for the API and background workers."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


_RESERVED = {
    "args",
    "asctime",
    "color_message",  # uvicorn: coloured copy of the message
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "taskName",
    "thread",
    "threadName",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _RESERVED and not key.startswith("_")
        }
        suffix = f" {extras}" if extras else ""
        base = (
            f"{self.formatTime(record, '%Y-%m-%dT%H:%M:%S%z')} "
            f"{record.levelname:<8} {record.name} — {record.getMessage()}{suffix}"
        )
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


_file_handler: RotatingFileHandler | None = None


def _detach_file_handler() -> None:
    global _file_handler
    if _file_handler is None:
        return
    for name in (None, "uvicorn"):
        logging.getLogger(name).removeHandler(_file_handler)
    _file_handler.close()
    _file_handler = None


def configure_logging(
    level: str = "INFO",
    as_json: bool = True,
    *,
    log_file: Path | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> None:
    """Log to stdout, and additionally to a rotating file when one is configured."""
    global _file_handler

    formatter = JsonFormatter() if as_json else TextFormatter()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    _detach_file_handler()
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            _file_handler = RotatingFileHandler(
                log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
            )
        except OSError as exc:
            # A file problem must never prevent the service from starting.
            logging.getLogger(__name__).warning(
                "Fichier de logs inutilisable : sortie standard seule",
                extra={"path": str(log_file), "error": str(exc)},
            )
        else:
            _file_handler.setFormatter(formatter)
            root.addHandler(_file_handler)
            # Uvicorn configures its own non-propagating logger: without this,
            # its tracebacks would be missing from the file.
            uvicorn_logger = logging.getLogger("uvicorn")
            if not uvicorn_logger.propagate:
                uvicorn_logger.addHandler(_file_handler)

    # Uvicorn access logs duplicate our request logs.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
