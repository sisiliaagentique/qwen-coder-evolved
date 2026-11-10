# Architecture — Qwen Coder Evolved

## 1. Inventaire mesuré (10/11/2026)

### Machine
| Élément | Valeur | Source |
|---|---|---|
| Machine | MacBook Pro, Apple M2 (GPU famille Apple8, Metal 4) | logs llama.cpp, survey LM Studio |
| OS | macOS 26.3.1 | survey matériel LM Studio |
| RAM unifiée | 16 Go ; budget GPU Metal recommandé 12,7 Go | Moniteur d'activité, logs Metal |
| Pression mémoire au moment de l'audit | 13,96 Go utilisés, 6,11 Go compressés, 1,05 Go de swap | Moniteur d'activité |
| Disque | 461 Go, **28 Go libres (95 % utilisé)** | `df` |
| Python / Node / Git | à confirmer par `scripts/audit.py` | — |

### LM Studio
| Élément | Valeur |
|---|---|
| Application | 0.4.12 (`/Applications/LM Studio.app`), mise à jour disponible (non appliquée) |
| Moteurs | llama.cpp Metal 2.14.0 (GGUF), MLX 1.14.0 (safetensors) |
| Serveur | `http://127.0.0.1:1234`, réseau local **désactivé**, authentification désactivée, CORS désactivé, chargement JIT actif (TTL 60 min) |
| Endpoints annoncés | LM Studio REST v1 (`/api/v1/*`), OpenAI-compatible (`/v1/models`, `/v1/chat/completions`, `/v1/completions`, `/v1/responses`, `/v1/embeddings`), Anthropic-compatible (annoncé dans l'UI) |
| Chargement du modèle | 29/29 couches sur GPU, flash attention activée, `n_ctx=4096`, `n_parallel=4` |
| Autres modèles | Nomic Embed Text v1.5 (Q4_K_M, 80 Mo), utile pour le RAG (étape 8) |
| CLI `lms` | binaire présent dans `~/.lmstudio/bin`, non installé dans le PATH |

### Modèle
Voir `config/model.lock.json` (hash, taille, contexte, template).
Recommandations de l'auteur : température 0,6-0,8, top-p 0,9, min-p 0,05-0,1, prompt système neutre,
Q6_K conseillé (on garde Q4_K_S : RAM et disque contraints).

## 2. Contraintes qui pilotent la stack
1. **Mémoire** : modèle 4,46 Go + KV cache. À 32k tokens le KV (28 couches × 4 têtes KV × 128 dim × 2 × fp16) ≈ 1,8 Go par séquence ; avec `n_parallel=4` le cache unifié reste partagé. La machine swappe déjà : viser 8-16k de contexte, à mesurer à l'étape 1.
2. **Disque** : 28 Go libres. Pas de copie de poids, pas de Q6_K, pas de checkpoint HF fp16 (~15 Go) avant libération d'espace. Bloquant potentiel pour l'étape 12.
3. **Fine-tuning** : un GGUF Q4 ne s'entraîne pas directement. Il faudra le checkpoint safetensors (abliterated ou base + même procédure Heretic) et MLX-LM pour un LoRA. 16 Go rend un QLoRA 7B possible mais serré. À évaluer à l'étape 12, sans rien télécharger avant.

## 3. Stack proposée (validée étape par étape)
- **Langage** : Python 3.11+ typé ; tests `unittest` (stdlib). `mypy`/`ruff`/`pytest` à ajouter plus tard avec accord (téléchargement).
- **Client LLM** : bibliothèque standard (`urllib`) vers l'API OpenAI-compatible de LM Studio, REST v1 LM Studio pour la gestion des modèles. Choix de l'étape 1 : zéro dépendance à télécharger ; `httpx` reste une option si un besoin mesuré apparaît.
- **Config** : `.env` + `config/*.toml`.
- **Sandbox** : workspace dédié `~/Developer/qwen-coder-evolved/workspace/`, chemins résolus et confinés ; exécution via sous-processus à liste blanche (étape 6).
- **Stockage** : SQLite (mémoire, FTS5), vecteurs légers plus tard.

## 3 bis. Client LM Studio (étape 1) — constats mesurés
| Constat (10/11/2026, LM Studio 0.4.12) | Conséquence dans le client |
|---|---|
| `/v1/*` OpenAI-compatible, `/api/v1/models` (REST LM Studio), `/v1/messages` Anthropic : tous présents | Chat via `/v1/chat/completions` ; métadonnées via `/api/v1/models` (repli `/api/v0`) |
| Endpoint inconnu → **HTTP 200** + `{"error": "Unexpected endpoint or method…"}` | Toute réponse portant un champ `error` est une erreur, quel que soit le code HTTP |
| `POST {}` sur un endpoint existant → erreur de validation | Détection des endpoints sans déclencher de génération |
| **Id de modèle inconnu → réponse servie silencieusement par le modèle chargé** | Verrou : `verify_model()` avant chat + rejet de toute réponse dont `model` ≠ id verrouillé |
| Pas d'endpoint de tokenisation ; `usage` exact renvoyé (aussi en streaming avec `include_usage`) | Estimation prudente (3 octets/token + surcoûts ChatML/outils), recalée sur `usage.prompt_tokens`, facteur borné [1 ; 3] |
| `seed` + `temperature=0` → sorties identiques | Reproductibilité exploitable pour le benchmark (étape 2) |
| `tool_calls` structurés renvoyés (format OpenAI), `trained_for_tool_use=false` côté LM Studio | Parsing prêt ; fiabilité du tool calling à mesurer à l'étape 2 |

Modules : `src/qce/config.py` (Settings, ModelLock, `.env`), `src/qce/lmstudio/{client,context,errors}.py`,
`src/qce/logging_setup.py` (logs rotatifs `logs/qce.log`, métadonnées seulement, filtre de jetons),
`src/qce/cli.py` (`qce check | models | chat`), `bin/qce` (lanceur sans installation).

## 3 ter. Évaluation (étape 2)
`src/qce/evaluation/` : `tasks.py` (chargement TOML, manifeste SHA-256), `sandbox.py` (exécution isolée
`sandbox-exec`), `extract.py` (extraction de code/réponse, détection de refus), `graders.py` (7 types de notation),
`runner.py` (exécution, validation, rapports), `sysinfo.py` (versions, mémoire). Jeu `benchmarks/v1/`.
Détails : [`benchmark.md`](benchmark.md).

## 3 quater. Agent lecture seule (étape 4)
```
question ─► modèle (tool_calls) ─► validation ─► exécution ─► résultat (marqué « données ») ─► modèle …
                                  │ schéma JSON strict (types, enum, bornes, clés inconnues)
                                  │ politique Workspace (realpath, confinement, sensibles)
                                  │ autorisation (auto lecture seule | --ask)
                                  └ anti-répétition, limite d'itérations, arrêt après 3 erreurs
```
- `src/qce/permissions/policy.py` : `Workspace.resolve()` (confinement, liens, `..`), motifs sensibles, `Limits`.
- `src/qce/tools/readonly.py` : 4 outils + schémas ; Git = liste fermée d'actions, options neutralisant hooks,
  fsmonitor, pager, diff externe et textconv, config globale ignorée, exécuté sous `sandbox-exec` sans écriture
  ni réseau ; le log Git n'expose ni noms ni e-mails.
- `src/qce/agent/` : boucle, compaction du contexte (anciens résultats retirés, le plus récent tronqué mais
  jamais supprimé), journal d'audit JSONL (métadonnées et empreintes seulement).

## 3 quinquies. Écriture validée et annulable (étape 5)
```
appel d'outil d'écriture ─► Proposition (diff calculé, RIEN n'est écrit)
   ─► validation humaine obligatoire (oui / non / non + commentaire renvoyé au modèle)
   ─► application : cible inchangée depuis la proposition ? → écriture atomique (tmp + rename, mode conservé)
   ─► journal + copie de l'état antérieur (data/checkpoints/<empreinte du workspace>/, hors workspace)
qce changes undo : ordre inverse, refus si le fichier a été modifié depuis (conflit) sauf --force
```
- `src/qce/tools/write.py` : `create_directory`, `create_file`, `edit_file` (exact unique → tolérant aux espaces si
  unique → erreur listant les lignes des occurrences), `insert_lines` ; interdits : hors workspace, sensibles, `.git/`,
  écriture à travers un lien, > 100 Ko ; suggestions « fichier du même nom » quand un chemin est introuvable.
- `src/qce/permissions/checkpoints.py` : journal JSONL en ajout seul, blobs par contenu, annulation avec conflits.
- `src/qce/agent/edit_agent.py` : prompt agnostique du langage ; une écriture ratée bloque les suivantes sur le même
  fichier dans le même tour ; relance unique si le modèle écrit un diff en texte au lieu d'appeler l'outil ; ≤ 30 écritures.
- Journaux : jamais de contenu écrit (seulement sa taille), même pour les appels invalides.

## 3 sexies. Exécution contrôlée et correction de bugs (étape 6)
```
run_command(command) ─► shlex (sans shell) ─► classify : auto | ask (validation) | deny
   ─► instantané des sources ─► sandbox-exec (réseau coupé*, écriture = workspace + tmp, /Users et sensibles illisibles)
   ─► sortie tronquée + fichiers modifiés signalés et annulables          (* sauf commande validée qui en a besoin)
qce fix : tests ─► [cycle ≤ 3 : localisation des sources + agent allégé (4 outils) ─► diffs validés ─► tests] ─► arrêt
```
Modules : `tools/executor.py`, `permissions/commands.py`, `agent/fix_loop.py` ; démos `examples/bugfix/`.
Note pour l'interface graphique : [`ui-integration.md`](ui-integration.md).

## 3 septies. Mémoire persistante (étape 7)
- `src/qce/memory/store.py` : SQLite par workspace (`data/memory/<empreinte>.sqlite`, hors workspace, 600), table
  `memories` + index FTS5 synchronisé par triggers, `memory_log` (opérations sans contenu), `secure_delete` + `VACUUM`.
- `src/qce/memory/secrets.py` : refus des secrets (motifs connus, affectations, URL à identifiants, Luhn, entropie).
- Agent : bloc « Mémoire du projet » (préférences et décisions, puis recherche ; ≤ 1 200 caractères, avec provenance),
  outils `memory_search` et `remember` (validation obligatoire, secrets refusés avant validation), relance si
  l'utilisateur demande de retenir sans appel de `remember`, relance puis avertissement si une citation `#id` n'existe pas.

## 4. Sandbox et retour arrière
- **Dépôt** : `~/Developer/qwen-coder-evolved/`. Le modèle reste dans `~/.lmstudio/models/` en lecture seule pour le projet.
- **Workspace agent** : `workspace/` (ignoré par Git), seul dossier où l'agent pourra écrire à partir de l'étape 5.
- **Retour arrière** :
  - Code : Git, un commit par étape terminée, tag `etape-N`.
  - Modèle : rien à restaurer, il n'est jamais touché. `scripts/audit.py` revérifie le SHA-256 ; en cas de divergence, re-télécharger le dépôt `nyan-ame/Qwen2.5-Coder-7B-Instruct-Abliterated-GGUF` (avec ton accord).
  - LM Studio : aucun réglage modifié par le projet. Seule action faite à l'étape 0 : démarrage du serveur et chargement du modèle, réversibles (bouton Status, Eject).
  - Désinstallation : supprimer le dossier du dépôt. Rien n'est installé au niveau système.

## 5. Structure cible (créée progressivement)
```
qwen-coder-evolved/
  README.md  PROGRESS.md  CLAUDE.md  .env.example  .gitignore
  config/model.lock.json
  docs/architecture.md
  scripts/audit.py
  reports/audit/
  # plus tard : src/{lmstudio,agent,tools,permissions,memory,rag,mcp,evaluation,ui}, tests/, training/
```
