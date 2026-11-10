"""Contrôle de la fenêtre de contexte.

LM Studio n'expose pas d'endpoint de tokenisation dans l'API OpenAI-compatible :
on estime donc côté client (prudemment), puis on recale l'estimation sur le
`usage.prompt_tokens` exact renvoyé par le serveur après chaque requête.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from typing import Any

from .errors import ContextOverflowError

log = logging.getLogger("qce.context")

Message = dict[str, Any]

# Surcoût du template ChatML par message (<|im_start|>role\n … <|im_end|>\n).
PER_MESSAGE_OVERHEAD = 5
# Préfixe système implicite ajouté par le template Qwen quand aucun système n'est fourni.
TEMPLATE_BASE_OVERHEAD = 30
# Préambule Hermes « # Tools … <tools></tools> … <tool_call> » (mesuré ≈ 120-150 tokens).
TOOLS_PREAMBLE = 150
MAX_FACTOR = 3.0


@dataclass
class TokenEstimator:
    """Estimation prudente : ~3 octets UTF-8 par token, recalée sur les mesures réelles."""

    bytes_per_token: float = 3.0
    factor: float = 1.0

    def raw(self, messages: list[Message], tools: list[dict[str, Any]] | None = None) -> int:
        total = TEMPLATE_BASE_OVERHEAD
        if tools:
            # Le template Hermes ajoute un préambule + le JSON des schémas d'outils.
            total += TOOLS_PREAMBLE + math.ceil(len(json.dumps(tools, ensure_ascii=False).encode("utf-8")) / self.bytes_per_token)
        for m in messages:
            content = m.get("content") or ""
            if not isinstance(content, str):
                content = str(content)
            total += PER_MESSAGE_OVERHEAD + math.ceil(len(content.encode("utf-8")) / self.bytes_per_token)
            if m.get("tool_calls"):
                # Les appels d'outils (nom + arguments JSON) font partie du prompt renvoyé au modèle.
                total += math.ceil(len(json.dumps(m["tool_calls"], ensure_ascii=False).encode("utf-8")) / self.bytes_per_token)
        return total

    def estimate(self, messages: list[Message], tools: list[dict[str, Any]] | None = None) -> int:
        return math.ceil(self.raw(messages, tools) * self.factor)

    def calibrate(self, messages: list[Message], actual_prompt_tokens: int, tools: list[dict[str, Any]] | None = None) -> None:
        """Recale le facteur sur la mesure serveur.

        Sous-estimer est dangereux (dépassement de contexte) : on remonte immédiatement.
        Surestimer coûte seulement du contexte : on redescend progressivement.
        Borné à [1, MAX_FACTOR] pour qu'une mesure aberrante ne bloque pas la session.
        """
        raw = self.raw(messages, tools)
        if raw <= 0 or actual_prompt_tokens <= 0:
            return
        observed = actual_prompt_tokens / raw
        f = observed if observed > self.factor else 0.7 * self.factor + 0.3 * observed
        self.factor = min(MAX_FACTOR, max(1.0, f))


@dataclass(frozen=True)
class FitResult:
    messages: list[Message]
    dropped: int
    estimated_prompt_tokens: int
    max_tokens: int


def fit_messages(
    messages: list[Message],
    context_length: int,
    max_tokens: int,
    estimator: TokenEstimator,
    safety_margin: float = 0.95,
    min_completion_tokens: int = 64,
    tools: list[dict[str, Any]] | None = None,
) -> FitResult:
    """Tronque l'historique (plus anciens d'abord) pour tenir dans la fenêtre.

    Toujours conservés : le message système initial et le dernier message.
    `max_tokens` est réduit si nécessaire, jamais sous `min_completion_tokens`.
    """
    if not messages:
        raise ValueError("aucun message")
    budget = int(context_length * safety_margin)
    head = [messages[0]] if messages[0].get("role") == "system" else []
    body = messages[len(head):]
    dropped = 0
    while True:
        candidate = head + body
        est = estimator.estimate(candidate, tools)
        if est + min_completion_tokens <= budget:
            break
        if len(body) <= 1:
            raise ContextOverflowError(
                f"prompt estimé à {est} tokens, fenêtre utilisable {budget} "
                f"(contexte chargé {context_length}). Raccourcis le message ou augmente le contexte."
            )
        # Retire le plus ancien échange ; évite de laisser une réponse assistant orpheline en tête.
        body = body[1:]
        dropped += 1
        while len(body) > 1 and body[0].get("role") in {"assistant", "tool"}:
            body = body[1:]
            dropped += 1
    effective_max = min(max_tokens, budget - est)
    if dropped:
        log.info("contexte: %d message(s) ancien(s) retiré(s)", dropped)
    if effective_max < max_tokens:
        log.info("contexte: max_tokens réduit %d -> %d", max_tokens, effective_max)
    return FitResult(candidate, dropped, est, effective_max)
