# PROGRESS — Qwen Coder Evolved

## Étape 0 — Audit, inventaire et sauvegarde
Statut : TERMINÉE. Audit natif exécuté sur le Mac le 10/11/2026 (`reports/audit/audit-20261110-101739.json`) : Python 3.15.1, Node 26.8.1, Git 2.55.0, uv 0.13.0, Homebrew 7.0.12, pas de Docker ; GGUF intact (SHA-256 conforme) ; toutes les sondes API OK.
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


## Étape 1 — Connexion fiable à LM Studio
Statut : TERMINÉE (en attente de validation)
Objectif : client local configurable pour l'API de LM Studio + CLI minimale `qce chat`, avec logs sans données sensibles.

Fichiers créés : `src/qce/{__init__,__main__,config,cli,logging_setup}.py`, `src/qce/lmstudio/{__init__,client,context,errors}.py`, `bin/qce`, `tests/{fake_lmstudio,test_client,test_context,test_live}.py`, `reports/audit/audit-20261110-*.json`.
Fichiers modifiés : `README.md`, `PROGRESS.md`, `docs/architecture.md` (§3 bis), `.env.example`.

Fonctionnalités :
- Détection réelle des endpoints sans génération (OpenAI `/v1`, REST LM Studio `/api/v1`, Anthropic `/v1/messages`).
- Chat non streamé et streaming SSE (texte, `tool_calls` fusionnés, `usage`, temps du 1er token, débit).
- Timeout (pas de retry sur timeout), retry limité avec backoff sur connexion refusée / 429 / 502 / 503 / 504 uniquement, erreurs typées (`ServerUnavailableError`, `RequestTimeoutError`, `APIError`, `ModelMismatchError`, `ContextOverflowError`, `NetworkPolicyError`).
- HTTP 200 + champ `error` traité comme une erreur (comportement réel de LM Studio).
- Contrôle de contexte : lecture du contexte chargé (4 096), troncature des messages les plus anciens (système et dernier message conservés), réduction de `max_tokens`, estimation recalée sur le `usage` exact.
- **Verrou abliterated** : vérification id + éditeur + quantification avant chat ; rejet de toute réponse servie par un autre modèle ; aucun prompt système injecté ; échantillonnage de l'auteur (0,7 / 0,9 / min-p 0,05).
- Politique réseau : refus de toute URL non locale sauf `QCE_ALLOW_NETWORK=true`.
- Logs `logs/qce.log` (rotatifs, ignorés par Git) : métadonnées uniquement, filtre de masquage des jetons.
- CLI : `qce check`, `qce models`, `qce chat` (interactif avec `/reset`, `/stats`, `/exit` ; one-shot ; stdin ; `--no-stream`, `--seed`, `--temperature`, `--max-tokens`, `--system`, `--stats`).

Commandes exécutées :
- `python3 scripts/audit.py` (×2, dont `--no-api`) ; sondes `curl` en lecture vers `127.0.0.1:1234`.
- `python3 -m unittest discover -s tests` ; `QCE_LIVE=1 python3 -m unittest tests.test_live -v` ; `bin/qce check|chat` (scénarios ci-dessous).
- Aucun téléchargement, aucune installation, aucun réglage LM Studio modifié.

Tests et résultats réels :
- Hors ligne : **26/26 OK** (faux serveur local : endpoints, retry, limite de retry, pas de retry sur 400 ni sur timeout, serveur arrêté, politique réseau, en-tête d'auth, verrou modèle ×4, streaming texte/outils/erreur, logs sans contenu ni jeton, CLI one-shot et serveur arrêté, contexte ×6).
- Contre LM Studio : **6/6 OK** — endpoints (REST v1, Anthropic présent) ; verrou vérifié (`nyan-ame`, `Q4_K_S`) ; `temperature=0` + `seed` = sorties identiques ; streaming ; `tool_calls` structurés (`get_time`, `{"city":"Paris"}`) ; historique de ~16 messages tronqué puis accepté par le serveur (1 852 tokens réels dans 4 096).
- CLI réelle : `qce check` OK ; one-shot Luau et PHP en streaming ; REPL multi-tour (historique conservé, `/reset` efficace) ; `--model autre-modele` refusé (code 2) ; `logs/qce.log` : 0 occurrence du contenu des prompts/réponses.
- GGUF revérifié après l'étape : SHA-256 conforme, **modèle inchangé**.

Mesures (contexte 4 096, `n_parallel=4`, M2 16 Go) :
- Temps du 1er token : 0,6 à 1,0 s sur prompts courts ; débit de génération en streaming : 16 à 24 tok/s.
- Estimateur de tokens : facteur recalé ≈ 1,16 sur texte français (estimation un peu au-dessus du réel = prudente).

Problèmes rencontrés et corrigés pendant l'étape :
- Le schéma d'outils (~300 tokens) n'était pas compté → facteur d'estimation monté à 5,03 et sur-troncature (il ne restait que 36 tokens). Corrigé : outils comptés, facteur borné [1 ; 3].
- Débit affiché en non-streamé trompeur (prefill inclus) → affiché seulement en streaming avec un échantillon ≥ 16 tokens.

Risques et limites :
- Arrêt de la génération côté serveur lors d'un Ctrl-C : la connexion est fermée, mais l'arrêt effectif dans LM Studio **n'est pas vérifié**.
- Le timeout est un délai d'inactivité (par lecture socket), pas une durée totale.
- Contexte chargé à 4 096 : vite saturé pour l'agent ; augmentation à 8-16k à mesurer (RAM) avant tout changement de réglage LM Studio, avec ton accord.
- Qualité observée (non mesurée) : la réponse « Luau » était du Lua générique, réponses parfois hors sujet au 2ᵉ tour à `temperature=0`. À quantifier à l'étape 2, pas de conclusion ici.
- Client Anthropic non implémenté (endpoint seulement détecté) : pas nécessaire pour l'instant.

Prochaine étape : Étape 2 — benchmark initial et reproductibilité.
**J'attends ton autorisation explicite avant de continuer.**
