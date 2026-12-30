"""API keys, kept in a file of their own with owner-only permissions.

They are not encrypted: the application must start without a password, so a decryption
key would have to sit next to the file and would protect nothing more. Keeping them out
of the database means that a copy or a backup of the database never contains them.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

SECRETS_FILE = "ai-secrets.json"


class SecretStore:
    """Maps a slot (the profile identifier) to its key and to the only origin allowed to receive it."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / SECRETS_FILE
        self._lock = threading.Lock()

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            if self.path.stat().st_mode & 0o077:
                self.path.chmod(0o600)
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # The exception is not logged: a JSON error could quote the file.
            logger.error("Fichier des clés API illisible", extra={"path": str(self.path)})
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, dict[str, str]]) -> None:
        if not data:
            self.path.unlink(missing_ok=True)
            return
        temporary = self.path.with_name(f".{SECRETS_FILE}.{uuid.uuid4().hex}")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as target:
                json.dump(data, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, slot: str, origin: str) -> str | None:
        """The key, only for the origin it was saved for."""
        with self._lock:
            entry = self._read().get(slot)
        return entry["key"] if entry and entry.get("origin") == origin else None

    def update(self, changes: dict[str, tuple[str, str] | None]) -> None:
        """Apply {slot: (key, origin)}; None removes the slot."""
        with self._lock:
            current = self._read()
            updated = dict(current)
            for slot, value in changes.items():
                if value is None:
                    updated.pop(slot, None)
                else:
                    updated[slot] = {"key": value[0], "origin": value[1]}
            if updated != current:
                self._write(updated)
