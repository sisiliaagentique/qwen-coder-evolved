"""Erreurs explicites du client LM Studio."""
from __future__ import annotations


class LMStudioError(Exception):
    """Base de toutes les erreurs du client."""


class NetworkPolicyError(LMStudioError):
    """URL non locale alors que QCE_ALLOW_NETWORK=false."""


class ServerUnavailableError(LMStudioError):
    """Serveur injoignable (LM Studio fermé ou serveur local arrêté)."""


class RequestTimeoutError(LMStudioError):
    """Aucune donnée reçue du serveur dans le délai imparti."""


class APIError(LMStudioError):
    """Le serveur a renvoyé une erreur (y compris HTTP 200 avec un champ `error`)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(f"[HTTP {status}] {message}" if status else message)
        self.status = status


class ModelMismatchError(LMStudioError):
    """Le modèle servi n'est pas le modèle abliterated verrouillé.

    LM Studio peut remplacer silencieusement un identifiant inconnu par le modèle
    chargé : on refuse alors la réponse plutôt que de travailler avec un autre modèle.
    """


class ContextOverflowError(LMStudioError):
    """Le prompt minimal (système + dernier message) dépasse la fenêtre de contexte."""
