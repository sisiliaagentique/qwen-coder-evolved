<p align="center"><img src="docs/assets/logo.png" alt="Logo Qwen Coder Evolved" width="160"></p>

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
Étape 3 — profils optimisés mesurés (terminée, en attente de validation). Voir [`PROGRESS.md`](PROGRESS.md).

## Modèle
| Champ | Valeur |
|---|---|
| Identifiant API | `qwen2.5-coder-7b-instruct-abliterated` |
| Base | Qwen/Qwen2.5-Coder-7B-Instruct (Apache-2.0) |
| Abliteration | Heretic (nyan-ame), licence Apache-2.0 |
| Format | GGUF v3, Q4_K_S, 4,46 Go |
| Contexte | 32 768 natif, 4 096 chargé par défaut |
| Tool calling | template Hermes ; `tool_calls` structurés renvoyés par le serveur (testé) |

## Démarrage rapide
Aucune dépendance à installer : bibliothèque standard Python ≥ 3.11 uniquement.
```bash
cp .env.example .env            # facultatif, les défauts conviennent
python3 scripts/audit.py        # audit lecture seule + hash du GGUF + sonde API locale
bin/qce check                   # endpoints, verrou du modèle, échange test
bin/qce chat                    # chat interactif en streaming (/reset, /stats, /exit)
bin/qce chat --stats "Écris une fonction Luau…"   # one-shot
echo "explique ce code" | bin/qce chat -          # depuis stdin
```
Prérequis : LM Studio ≥ 0.4.12, serveur local démarré sur `127.0.0.1:1234`, modèle chargé.

### Verrou abliterated
`qce` refuse de travailler avec un autre modèle que celui de `config/model.lock.json`
(id, éditeur `nyan-ame`, quantification `Q4_K_S`) et **rejette toute réponse servie par un autre
modèle** (LM Studio substitue silencieusement un id inconnu par le modèle chargé).
Aucun prompt système n'est injecté par défaut. `--allow-other-model` désactive le verrou (déconseillé).

### Profils
Prompts système et paramètres réversibles dans [`config/profiles.toml`](config/profiles.toml) :
`code` (défaut, retenu par mesure), `none` (comportement d'origine), `debug`, `review`, `documentation`.
Comparaison avant/après : [`reports/step3-comparison.md`](reports/step3-comparison.md).
```bash
bin/qce profiles
bin/qce chat --profile debug
bin/qce bench run --split dev --profile code --label essai
```
Un profil qui contiendrait une consigne de refus ou de moralisation est rejeté au chargement
(garde-fou abliterated), et aucun profil n'est adopté sans mesure du non-refus.

### Benchmark
```bash
bin/qce bench validate                       # vérifie les 53 tâches avec leurs solutions de référence
bin/qce bench run --split all --label baseline
```
Méthodologie, splits dev/test, sandbox et limites : [`docs/benchmark.md`](docs/benchmark.md).

### Tests
```bash
python3 -m unittest discover -s tests            # hors ligne (faux serveur local)
QCE_LIVE=1 python3 -m unittest tests.test_live -v  # contre LM Studio réel
```

## Principes
- Local d'abord, aucun appel distant sans accord explicite.
- Moindre privilège : workspace sandbox, validation des commandes, journal d'audit.
- Mesurer avant d'optimiser, ne jamais annoncer un gain non mesuré.
- Une étape de la feuille de route à la fois (voir `docs/architecture.md`).
