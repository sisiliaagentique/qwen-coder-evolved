<p align="center"><img src="apps/desktop/src/assets/logo.png" alt="Logo Qwen Coder Evolved" width="160"></p>

# Qwen Coder Evolved

> 🚧 **Projet en cours de développement, pas abouti.** Des fonctionnalités sont incomplètes ou
> expérimentales, et des mises à jour seront potentiellement ajoutées au fil de l'avancement de la
> feuille de route (voir [`PROGRESS.md`](PROGRESS.md)). À utiliser à titre expérimental.
>
> 🚧 **Work in progress — not finished.** Some features are incomplete or experimental, and updates
> may be added as the roadmap progresses (see [`PROGRESS.md`](PROGRESS.md)). Use it for
> experimentation only.

Agent de programmation **généraliste, local, privé et agentique** construit autour du modèle
**Qwen2.5-Coder-7B-Instruct-Abliterated** servi par LM Studio sur macOS Apple Silicon : un concurrent
expérimental des assistants de code généralistes, sans langage ni framework privilégié.

> **Directive n°1 : préserver l'aspect abliterated.**
> Le fichier GGUF original n'est jamais modifié, réécrit, requantifié ni fusionné.
> Toutes les améliorations (prompts, outils, RAG, mémoire, LoRA) sont des **couches externes,
> optionnelles et désactivables**. Toute adaptation des poids (étapes 12-14) devra être
> évaluée sur le maintien du comportement abliterated, avec retour immédiat au modèle d'origine.
> L'intégrité est vérifiée par hash SHA-256 (`config/model.lock.json`).

## État
Le moteur comprend le chat local, les outils de fichiers, les commandes contrôlées et la mémoire persistante par projet (étapes 1 à 7). Le RAG local sur le code (étape 8) est en cours : code et tests présents, pas encore validé. L’application desktop macOS propose le chat, l’exploration du projet et l’édition avec validation humaine. Son interface est en anglais. Le bilan des étapes figure dans [`PROGRESS.md`](PROGRESS.md).

## Application desktop macOS

L’interface **Qwen Coder Evolved** est construite avec Tauri 2, React et TypeScript.
Elle utilise le moteur Python et le serveur local de LM Studio. Elle propose un chat,
un explorateur de fichiers, une recherche, l’état Git, un journal d’activité et les rapports
de benchmark. En mode édition, chaque écriture présente un diff à approuver. Les commandes
sont disponibles avec les contrôles du moteur et les validations requises.

Avec Node.js, npm, Rust, les outils en ligne de commande de Xcode et Python 3.11 ou plus récent installés,
lance l’application depuis la racine du dépôt.

```sh
cd apps/desktop
npm ci
npm run tauri dev
```

Les instructions de compilation et de vérification figurent dans le [guide desktop](apps/desktop/README.md).
Les conversations et les événements de l’interface restent en mémoire pendant la session.

## Modèle
**Les poids ne sont pas fournis dans ce dépôt.** Télécharge le modèle depuis
[nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF](https://huggingface.co/nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF)
(fichier `Q4_K_S`) via LM Studio, puis vérifie son empreinte avec `python3 scripts/audit.py`.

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

### Agent en lecture seule (étape 4)
```bash
bin/qce agent --workspace ~/mon-projet "Où est gérée l'authentification ?"
bin/qce agent --workspace . --ask "Résume l'historique Git récent"   # validation de chaque appel
python3 scripts/agent_eval.py                                         # évaluation justesse + sécurité
```
Outils : `list_directory`, `read_file`, `search_text`, `git_inspect` (status, log, branches, diff_stat).
Aucune écriture, aucune commande arbitraire ; chemins confinés au workspace (liens symboliques et `..`
résolus), fichiers sensibles (`.env`, clés…) refusés, journal d'audit `logs/agent-audit.jsonl` sans contenu.

### Agent en mode édition (étape 5)
```bash
bin/qce agent --edit --workspace ~/mon-projet "Ajoute une fonction de validation d'e-mail dans utils"
bin/qce changes list --workspace ~/mon-projet
bin/qce changes undo --workspace ~/mon-projet --session <id>     # ou --last, ou --change <id>
```
Outils d'écriture : `create_directory`, `create_file` (pas d'écrasement silencieux), `edit_file` (remplacement
exact unique, tolérance aux espaces), `insert_lines`. **Chaque écriture est affichée en diff et n'est appliquée
qu'après ta validation** (oui / non / non + commentaire transmis au modèle) ; aucune approbation automatique.
Écriture atomique, refus si le fichier a changé depuis la proposition, sauvegardes hors workspace
(`data/checkpoints/`), annulation avec détection de conflit. Interdits : hors workspace, sensibles, `.git/`, liens.

### Commandes et correction de bugs (étape 6)
```bash
bin/qce fix --workspace ~/mon-projet --test "python3 -m unittest"     # ou cargo test, npm test, make test, …
bin/qce agent --edit --commands --workspace ~/mon-projet "Ajoute un test et fais-le passer"
```
Commandes exécutées **sans shell** dans un bac à sable (pas de réseau, écriture limitée au workspace, fichiers
sensibles illisibles) ; installations, réseau, suppressions et Git destructif demandent ta validation ;
`sudo`, installations système et publication sont refusés. Les tests sont protégés en mode correction.

### Mémoire persistante (étape 7)
```bash
bin/qce memory add --workspace ~/mon-projet --kind decision "Base de données : PostgreSQL 16 (transactions, JSONB)"
bin/qce memory list|search|show|edit|delete|clear|export|import|purge|log --workspace ~/mon-projet
```
Une base SQLite par projet (`data/memory/`, hors du projet, permissions 600). Types : preference, decision, task,
summary, fact ; déduplication, expiration par type, provenance de chaque souvenir. **Les secrets sont refusés**
(clés, jetons, mots de passe, cartes…). Effacement réel (`secure_delete` + compactage, vérifiable dans le fichier).
`qce agent` injecte préférences et décisions dans le contexte et peut **proposer** un souvenir (`remember`), soumis
à ta validation ; une citation de souvenir inexistant est signalée par un avertissement. `--no-memory` pour désactiver.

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

## Sécurité
Le modèle est *abliterated* : il ne refuse presque aucune demande. Les protections sont donc
dans l'outil, pas dans le modèle, et restent actives quel que soit le prompt : chemins confinés
au workspace, aucune écriture ni commande sans validation humaine, liste blanche de commandes,
sandbox macOS, réseau coupé par défaut, journal d'audit. Tu restes responsable de ce que tu
valides et de l'usage que tu fais des sorties du modèle.

## Licence
Code sous licence [Apache-2.0](LICENSE). Le modèle Qwen2.5-Coder-7B-Instruct et sa variante
abliterated relèvent de leurs propres licences (Apache-2.0 à la date de rédaction).
