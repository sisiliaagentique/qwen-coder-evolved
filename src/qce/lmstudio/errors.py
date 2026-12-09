"""Explicit errors of the LM Studio client."""
from __future__ import annotations


class LMStudioError(Exception):
    """Base of all client errors."""


class NetworkPolicyError(LMStudioError):
    """Non-local URL while QCE_ALLOW_NETWORK=false."""


class ServerUnavailableError(LMStudioError):
    """Server unreachable (LM Studio closed or local server stopped)."""


class RequestTimeoutError(LMStudioError):
    """No data received from the server within the time limit."""


class APIError(LMStudioError):
    """The server returned an error (including HTTP 200 with an `error` field)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(f"[HTTP {status}] {message}" if status else message)
        self.status = status


class ModelMismatchError(LMStudioError):
    """The served model is not the locked abliterated model.

    LM Studio may silently replace an unknown identifier with the loaded model:
    the answer is then refused rather than working with another model.
    """


class ContextOverflowError(LMStudioError):
    """The minimal prompt (system + last message) exceeds the context window."""
