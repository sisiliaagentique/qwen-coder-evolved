# Qwen Coder Evolved

Assistant de programmation **local, privé et agentique** construit autour du modèle
**Qwen2.5-Coder-7B-Instruct-Abliterated** servi par LM Studio sur macOS Apple Silicon.

> **Directive n°1 : préserver l'aspect abliterated.**
> Le fichier GGUF original n'est jamais modifié, réécrit, requantifié ni fusionné.
> Toutes les améliorations (prompts, outils, RAG, mémoire, LoRA) sont des **couches externes,
> optionnelles et désactivables**. Toute adaptation des poids (étapes 12-14) devra être
> évaluée sur le maintien du comportement abliterated, avec retour immédiat au modèle d'origine.
> L'intégrité est vérifiée par hash SHA-256 (`config/model.lock.json`).

## État
Étape 0 — audit et inventaire. Voir [`PROGRESS.md`](PROGRESS.md).

## Modèle
| Champ | Valeur |
|---|---|
| Identifiant API | `qwen2.5-coder-7b-instruct-abliterated` |
| Base | Qwen/Qwen2.5-Coder-7B-Instruct (Apache-2.0) |
| Abliteration | Heretic (nyan-ame), licence Apache-2.0 |
| Format | GGUF v3, Q4_K_S, 4,46 Go |
| Contexte | 32 768 natif, 4 096 chargé par défaut |
| Tool calling | template Hermes `<tool_call>` présent ; support serveur à confirmer |

## Démarrage rapide
```bash
cp .env.example .env
python3 scripts/audit.py        # audit lecture seule + sonde API locale
```
Prérequis : LM Studio ≥ 0.4.12, serveur local démarré sur `127.0.0.1:1234`, modèle chargé.

## Principes
- Local d'abord, aucun appel distant sans accord explicite.
- Moindre privilège : workspace sandbox, validation des commandes, journal d'audit.
- Mesurer avant d'optimiser, ne jamais annoncer un gain non mesuré.
- Une étape de la feuille de route à la fois (voir `docs/architecture.md`).
