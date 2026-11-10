# PROGRESS — Qwen Coder Evolved

## Étape 0 — Audit, inventaire et sauvegarde
Statut : TERMINÉE côté audit et structure. Une vérification reste à faire sur le Mac natif : `python3 scripts/audit.py`.
Objectif : inventaire reproductible, modèle original identifié et intact, structure de projet et plan de retour arrière.

Fichiers créés : `README.md`, `PROGRESS.md`, `CLAUDE.md`, `docs/architecture.md`, `.gitignore`, `.env.example`, `config/model.lock.json`, `scripts/audit.py`, `reports/audit/`.

Actions réalisées :
- Lecture seule de `~/.lmstudio` : métadonnées du modèle, en-tête GGUF (parsing sans écriture), réglages (jetons masqués), logs serveur.
- SHA-256 du GGUF : `7229d42a…bc09` (enregistré dans `config/model.lock.json`).
- LM Studio (via l'interface) : serveur local démarré, modèle chargé avec les réglages par défaut. **Aucun réglage modifié.**
- Mémoire relevée dans le Moniteur d'activité.

Tests et résultats réels :
- Modèle identifié : `nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF`, Q4_K_S, 7,6B, contexte natif 32 768, licence Apache-2.0 (base Qwen2.5-Coder-7B-Instruct, abliteration Heretic).
- Chargement : 29/29 couches sur GPU Metal, flash attention, `n_ctx=4096`, état READY.
- Template de chat : tool calling Hermes `<tool_call>` présent.
- `scripts/audit.py` : compile et produit un JSON valide (testé hors Mac, sans API).
- **Non testé à ce stade** : requêtes HTTP vers l'API (la VM de Claude ne peut pas joindre le localhost du Mac), versions Python/Node/Git sur macOS, retour structuré des `tool_calls` par le serveur, endpoint Anthropic.

Mesures : RAM 16 Go (13,96 utilisés, 6,11 compressés, swap 1,05 Go) ; budget Metal 12,7 Go ; disque 28 Go libres sur 461.

Risques et limites :
- **Disque à 95 %** : bloquant pour tout checkpoint d'entraînement (étapes 12-13).
- Pression mémoire déjà élevée sans le modèle : contexte long et apps lourdes ouvertes en parallèle feront swapper.
- Q4_K_S < Q6_K recommandé par l'auteur : légère perte de qualité possible, à mesurer à l'étape 2.
- L'abliteration peut dégrader légèrement le suivi d'instructions sur des cas limites (note de l'auteur), à mesurer à l'étape 2.
- Git : le dossier connecté interdit la suppression de fichiers, donc les commits depuis la VM de Claude peuvent laisser des `.lock`.

Prochaine étape : Étape 1 — client LM Studio fiable + `qce chat`.
**J'attends ton autorisation explicite avant de continuer.**
