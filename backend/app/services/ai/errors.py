"""Errors of the AI features. Messages are shown as is: never put remote text in them."""

from __future__ import annotations

from typing import Any

from ...errors import AppError


class AiError(AppError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "ai_error",
        status_code: int = 502,
        retryable: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message, status_code=status_code, code=code, retryable=retryable, extra=extra
        )


class ContextExceeded(AiError):
    def __init__(self) -> None:
        super().__init__(
            "Le texte dépasse la taille de contexte du modèle. Augmentez-la dans les "
            "réglages IA ou choisissez un modèle qui lit des textes plus longs.",
            code="ai_context_exceeded",
        )


class InvalidOutput(AiError):
    def __init__(self) -> None:
        super().__init__(
            "Le modèle n'a pas renvoyé un résultat exploitable malgré plusieurs essais. "
            "Réessayez ou choisissez un autre modèle dans les réglages IA.",
            code="ai_invalid_output",
            retryable=True,
        )
