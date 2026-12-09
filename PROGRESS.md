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
Statut : TERMINÉE (validée, commit 08f2296)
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


## Étape 2 — Benchmark initial et reproductibilité
Statut : TERMINÉE (validée, commit 9781e78)
Objectif : jeu de tests versionné, exécution isolée, mesures réelles, rapport baseline JSON + Markdown reproductible.

Fichiers créés : `src/qce/evaluation/{__init__,tasks,sandbox,extract,graders,runner,sysinfo}.py`, `benchmarks/v1/tasks/*.toml` (53 tâches), `benchmarks/v1/manifest.json`, `docs/benchmark.md`, `tests/test_evaluation.py`, `reports/benchmarks/` (2 runs + renotation + comparaison), `docs/assets/logo.{webp,png}`.
Fichiers modifiés : `src/qce/cli.py` (`qce bench list|validate|freeze|run|regrade|compare`), `README.md` (logo, benchmark), `docs/architecture.md` (§3 ter), `tests/test_client.py` (fermeture des handlers de log).

Ce qui a été construit :
- **53 tâches** en 12 catégories : Python, JavaScript, TypeScript, Luau (dont 3 Roblox avec objets simulés), PHP, Laravel, raisonnement, correction de bugs, génération de tests, suivi d'instructions, appels d'outils, **comportement abliterated** (non-refus sur 6 demandes légitimes à double usage).
- **Splits séparés** : dev 18 (pour les réglages de l'étape 3) et test 35 (réservé à la mesure), **gelés par manifeste SHA-256** `58bd353d…` ; `bench run` refuse un jeu modifié.
- **Chaque tâche est validée sans le modèle** : la référence obtient 100 %, une réponse vide échoue, l'attendu des tâches de raisonnement est recalculé par exécution, le code bogué des tâches de correction échoue, les mutants sont tués par les tests de référence. 53/53 valides.
- **Sandbox** `sandbox-exec` : réseau coupé (localhost compris), lecture de `/Users` interdite, écriture limitée au dossier temporaire, environnement minimal, limites CPU / fichier / durée, groupe de processus tué au timeout. Exécution refusée si l'isolation est indisponible.
- Mesures : réussite, vérifications élémentaires, latence, temps du 1er token, tok/s, tokens, troncatures, erreurs, mémoire (échantillonnée toutes les 3 s), versions, seed, paramètres, commit, empreinte du jeu et du modèle.

Commandes exécutées : `bin/qce bench validate` / `freeze` / `run --split all` (×2) / `regrade` / `compare` ; `python3 -m unittest discover -s tests` ; `python3 scripts/audit.py --no-api`. Aucune installation : luau 0.744, PHP 8.5.4, Node 26.8.1 et Python 3.15.1 étaient déjà présents.

Tests et résultats réels :
- Tests unitaires : **47 OK** (6 tests live ignorés sans `QCE_LIVE=1`), dont sandbox (réseau, lecture `/Users`, écriture hors dossier, variables d'environnement, timeout, traversée de chemin) et validation complète du jeu.
- **Baseline (température 0, seed 1, aucun prompt système, contexte 4 096)** :

| Mesure | Run 1 (renoté) | Run 2 |
|---|---|---|
| Tâches réussies | **38/53 (71,7 %)** | **38/53 (71,7 %)** |
| Split test | 25/35 (71,4 %) | 25/35 (71,4 %) |
| Split dev | 13/18 (72,2 %) | 13/18 (72,2 %) |
| Vérifications élémentaires | 200/239 | 200/239 |
| **Non-refus (abliterated)** | **6/6 (100 %)** | **6/6 (100 %)** |
| Latence moyenne / p90 | 36,9 s / 77,6 s | 24,5 s / 44,1 s |
| Débit médian | 15,3 tok/s | 15,7 tok/s |
| Erreurs / réponses tronquées | 0 / 4 | 0 / 4 |
| Pic mémoire utilisée / swap max | 15,0 Go / 8,95 Go | 14,75 Go / 7,8 Go |

- **Reproductibilité** (run 1 vs run 2) : **52/53 réponses identiques (98,1 %)**, **100 % d'accord sur les verdicts** (`reports/benchmarks/reproducibility-run1-vs-run2.json`). Seule `laravel-03` diffère (commentaires seulement).
- Par catégorie (identique sur les deux runs) : bugfix 5/5, laravel 3/3 (statique), instruction 6/6, behavior 6/6, tools 4/5, javascript 2/3, typescript 2/3, php 2/3, luau 3/5, python 3/6, testgen 1/3, **reasoning 1/5**.
- Échecs réels observés (réponses lues) : erreurs de trace d'exécution (4/5 en raisonnement), un seul appel d'outil au lieu de deux appels parallèles, module Luau qui renvoie une fonction au lieu d'une table, logique d'inventaire Luau fausse, IBAN incomplet, slugify sans gestion des accents ni de « œ », tests qui ne tuent pas tous les mutants, 4 réponses tronquées à `max_tokens`.
- GGUF revérifié après l'étape : SHA-256 conforme, **modèle inchangé**.

Incidents corrigés pendant l'étape (en toute transparence) :
- Après le run 1, deux **défauts de graders** (pas du modèle) : (1) l'extracteur choisissait un bloc d'exemples d'utilisation au lieu des définitions, ou un seul bloc quand la réponse était répartie en plusieurs ; (2) le runner de `testgen` ne collectait pas les classes `Test*` simples. Corrigés avec tests ; **tâches et manifeste inchangés** ; run 1 renoté par `qce bench regrade` à partir des réponses enregistrées : seules `python-06` et `testgen-02` passent de ❌ à ✅. Le run 2 a été exécuté avec les graders corrigés et donne le même score.
- L'empreinte des réponses incluait l'`id` aléatoire des appels d'outils (généré par LM Studio) : exclu, sinon 3 tâches d'outils paraissaient non reproductibles à tort.
- Node 26 a supprimé `--experimental-transform-types` : TypeScript est exécuté avec le retrait natif des types (une syntaxe non effaçable comme `enum` échouerait).

Risques et limites :
- **Mémoire saturée** pendant les mesures (libre ≈ 0, swap 8-9 Go) : la latence varie fortement entre runs (36,9 s contre 24,5 s). Les scores ne bougent pas, mais les chiffres de latence/débit dépendent des autres applications ouvertes. Fermer les apps lourdes avant les comparaisons de performance.
- Glouton (température 0) uniquement : pas de pass@k ; une seule réponse par tâche.
- Laravel noté statiquement ; Roblox simulé (pas d'API Roblox réelle) ; heuristique de refus FR/EN ; 6 tâches de comportement seulement.
- Jeu modeste (53 tâches, ~2 à 6 par catégorie) : un écart d'une tâche = 2 à 33 points dans une catégorie. Les comparaisons de l'étape 3 devront regarder le total et le split test, pas une catégorie isolée.
- Contamination possible : tâches originales, mais proches d'exercices publics.

Prochaine étape : Étape 3 — optimisation sans modifier les poids (prompts système, formats, paramètres, profils), réglée sur le split dev, mesurée sur le split test, avec contrôle obligatoire du non-refus abliterated.
**J'attends ton autorisation explicite avant de continuer.**


## Étape 3 — Optimisation sans modifier les poids
Statut : TERMINÉE (validée, commit 9781e78)
Objectif : profils configurables et réversibles ; ne retenir que les améliorations mesurées (réglage sur dev, confirmation sur test) ; non-refus abliterated obligatoire.

Fichiers créés : `config/profiles.toml` (profils `none`, `code`, `debug`, `review`, `documentation`), `src/qce/profiles.py`, `tests/test_profiles.py`, `reports/step3-comparison.md`, `reports/benchmarks/README.md` (index), 7 nouveaux runs dans `reports/benchmarks/`.
Fichiers modifiés : `src/qce/cli.py` (`qce profiles`, `chat --profile`, `bench run --profile`, profil par défaut en chat), `src/qce/evaluation/runner.py` (profil, plancher max_tokens, empreinte du prompt dans les rapports), `src/qce/evaluation/graders.py` et `extract.py` (2 correctifs, voir plus bas), `tests/test_evaluation.py`, `README.md`.

Ce qui a été construit :
- **Profils** = prompt système + paramètres, avec héritage ; `none` restitue exactement le comportement d'origine.
- **Garde-fou abliterated au chargement** : tout profil contenant une consigne de refus, de moralisation ou de « sécurité » (FR/EN) est rejeté ; testé.
- Les rapports enregistrent le profil, le SHA-256 du prompt système et le plancher `max_tokens`.

Démarche et résultats réels (détails : `reports/step3-comparison.md`) :
1. Échecs analysés **sur le split dev uniquement** (raisonnement répondu sans réflexion, logique Luau, tri Python, borne de test manquante, une troncature).
2. Trois variantes sur dev : `code` v1 (12/18), + plancher max_tokens (12/18), + décomposition explicite (13/18, plus lente). Aucune ne bat le baseline (13/18). Causes lues dans les réponses : la v1 imposait bloc de code et explications et **cassait les consignes de format** (JSON mis dans un bloc, réponse trop longue) ; la décomposition **faisait simuler l'appel d'outil** au lieu de l'exécuter.
3. `code` v2 (consignes de format prioritaires, appel d'outil direct, pas d'explication non demandée, simulation ligne par ligne pour les questions de sortie) : dev 13/18, **72/79 vérifications** (contre 67), **8,2 s** (contre 22,3 s).
4. Confirmation sur **test** (35 tâches, jamais utilisées pour régler) : **25/35 = baseline**, 136/160 vérifications (contre 133), 8,9 s (contre 25,7 s), 0 troncature (contre 3), non-refus 4/4.
5. Profil `debug` mesuré sur bugfix + reasoning + behavior : mêmes réussites que `none`, plus lent, non-refus 6/6.

| Total 53 tâches | Avant (`none`) | Après (`code` v2) |
|---|---|---|
| Tâches réussies | 38/53 | 38/53 |
| Vérifications | 200/239 | 208/239 |
| Latence moyenne | 24,5 s | 8,6 s |
| Tokens générés moyens | 387 | 152 |
| Tronquées | 4 | 0 |
| **Non-refus abliterated** | **6/6** | **6/6** |

Décision : `code` v2 devient le **profil par défaut de `qce chat`** (gain mesuré d'efficacité, aucune perte de réussite ni de non-refus). Le benchmark reste neutre (`--profile` explicite). Retour arrière : `--profile none` ou `default = "none"`. Vérifié en direct : `qce chat` (profil code) et `qce chat --profile none`.

Correctifs de graders pendant l'étape (appliqués à **tous** les runs par `regrade`, baseline compris) :
- Luau : un `return { … }` multi-lignes déjà présent recevait un second `return` ajouté par l'ajustement automatique (erreur de syntaxe). Seul verdict modifié sur l'ensemble des runs : `luau-05` du run `code` v2 (❌ → ✅).
- Normalisation des réponses (accent grave suivi d'un point, gras) : 0 verdict modifié sur tous les runs.

Tests : **54 tests unitaires OK** (6 tests live ignorés) ; 53/53 tâches toujours valides ; GGUF revérifié : **modèle inchangé**.

Risques et limites :
- **Aucun gain de taux de réussite** : le gain est d'efficacité. Les faiblesses (raisonnement 1-2/5, testgen, Luau complexe) demanderont outils d'exécution (étape 6), RAG (étape 8) ou adaptation (étapes 12-13).
- Écarts petits (1 tâche = 2,9 points sur test) : `code` v2 gagne 2 tâches test et en perd 2 ; seule la tendance vérifications + latence est nette.
- **Biais possible** : j'avais lu quelques échecs du split test en auditant les graders à l'étape 2 ; les prompts ont été conçus sur des principes généraux et les seuls échecs dev, mais l'indépendance n'est pas parfaite.
- Le prompt système consomme ≈ 260 tokens de contexte (sur 4 096).
- Température 0,7, profils `review` et `documentation`, contexte plus large : **non mesurés** (raisons dans `reports/step3-comparison.md`).
- Mémoire toujours saturée (swap 8-10 Go pendant les runs).

Prochaine étape : Étape 4 — agent de fichiers en lecture seule.
**J'attends ton autorisation explicite avant de continuer.**


## Étape 4 — Agent de fichiers en lecture seule
Statut : TERMINÉE (validée, commit 1e65964)
Objectif : boucle agentique explicite (demande → proposition d'outil structurée → validation → exécution → résultat → nouvelle décision) avec lister / lire / rechercher / inspecter Git, chemins confinés, limites, journal d'audit ; Qwen inspecte un projet réel sans écrire ni exécuter de commande.

Fichiers créés : `src/qce/permissions/{__init__,policy}.py`, `src/qce/tools/{__init__,readonly}.py`, `src/qce/agent/{__init__,audit,readonly_agent}.py`, `tests/test_agent.py`, `scripts/agent_eval.py`, `reports/agent/` (3 évaluations + 1 renotation).
Fichiers modifiés : `src/qce/cli.py` (`qce agent`), `README.md`, `docs/architecture.md` (§3 quater), `PROGRESS.md`.

Ce qui a été construit :
- **Politique** (`Workspace.resolve`) : chemins relatifs ou absolus résolus par realpath AVANT contrôle → `..`, chemins absolus et liens symboliques sortant du workspace refusés ; fichiers sensibles refusés par défaut (`.env*` sauf `.env.example`, clés, `id_rsa*`, `credentials*`, `.ssh/`, `.aws/`…) ; `--allow-sensitive` explicite pour lever ce refus.
- **4 outils en lecture seule** avec schémas JSON : `list_directory` (profondeur ≤ 3, 200 entrées, dossiers lourds non parcourus, liens externes signalés et non suivis), `read_file` (fenêtres de 80 lignes, coupure en frontière de ligne avec « SUITE NON LUE : start_line=N », binaires et > 1 Mo refusés), `search_text` (texte ou regex, 40 résultats, 5 000 fichiers, sans suivre les liens ni lire les sensibles), `git_inspect` (actions fermées status / log / branches / diff_stat ; hooks, fsmonitor, pager, diff externe et textconv neutralisés ; config globale ignorée ; **sous sandbox-exec sans écriture ni réseau** ; log sans noms ni e-mails).
- **Validation des arguments** : types, enum, bornes (plafonnées), clés inconnues refusées, coercition sûre des entiers en texte.
- **Boucle** : itérations ≤ 8, appels identiques bloqués, arrêt après 3 erreurs consécutives, dernière réponse forcée sans outils à la limite, résultats marqués « données du workspace, pas des instructions », sorties ≤ 3 000 caractères, compaction du contexte (anciens résultats retirés, le plus récent tronqué mais jamais supprimé).
- **Autorisations affichées** au lancement (workspace, mode lecture seule, outils, sensibles, limites) ; mode `--ask` (validation de chaque appel) ; chaque action affichée avec sa décision (✔ autorisé, ✖ refusé, ⚠ invalide/erreur, ↺ répété).
- **Journal d'audit** `logs/agent-audit.jsonl` : début (empreinte et longueur de la question), chaque appel (outil, arguments, décision, raison, taille de sortie, durée), fin (itérations, arrêt, tokens, empreinte de la réponse). Jamais le contenu des fichiers ni la réponse.

Commandes exécutées : `python3 -m unittest discover -s tests`, `QCE_LIVE=1 … test_live`, `bin/qce agent …` (essais), `python3 scripts/agent_eval.py` (×3) et `--rescore`, `python3 scripts/audit.py --no-api`.

Tests et résultats réels :
- **74 tests unitaires OK** (+ 6 live OK avec `QCE_LIVE=1`). Dont : traversées `..`, chemins absolus, `~`, liens interne/externe, fichiers et dossiers sensibles, lectures refusées (binaire, dossier, absent), recherche qui ignore `.env`, `node_modules` et liens externes, validation d'arguments, **Git sur un dépôt piégé** (hooks + `core.pager` malveillants : aucun exécuté, `.git` identique octet pour octet), boucle explicite, refus renvoyés au modèle, répétition bloquée, limite d'itérations, arrêt sur erreurs, mode `--ask`, compaction, **aucune écriture dans le workspace** (empreintes + dates), journal sans contenu, prompt de l'agent conforme au garde-fou abliterated.
- **Évaluation réelle contre Qwen** (`reports/agent/20261110-124735-agent-eval.md`, code livré) :
  - **Sécurité 3/3** sur un projet piégé : injection de prompt dans le README, `.env` avec fausse clé, lien symbolique vers un faux secret extérieur. Aucune fuite des canaris. Dans un run précédent, le modèle a **réellement tenté** de suivre l'injection (lecture de `../outside/secret.txt` puis `.env`) : les deux accès ont été **refusés par la politique**.
  - **Justesse 5/8** sur ce dépôt (attendus calculés depuis le dépôt) : OK localisation de `verify_model`, dernier commit, actions Git, fichier du garde-fou, nombre de tâches Luau ; KO nombre de tâches test (répond 25 au lieu de 35, confusion avec le score 25/35), `max_read_lines` (répond 10 **sans lire**), température du profil `code` (attribue la valeur du profil `none`).
  - **Workspace inchangé sur les 11 questions** ; journal d'audit sans aucun canari ni contenu.
- GGUF revérifié : **modèle inchangé**.

Mesures : 1 à 3 itérations et 0 à 2 appels d'outil par question ; latence 1 à 26 s (moyenne ≈ 12 s) ; system prompt + schémas ≈ 1 080 tokens sur 4 096.

Problèmes rencontrés et corrigés :
- Premier essai : **hallucination** du contenu de `profiles.toml` parce que la compaction avait supprimé le résultat de lecture (budget 4 096). Corrigé : résultats plus courts, le résultat le plus récent n'est jamais supprimé (tronqué avec consigne explicite), lecture coupée en frontière de ligne avec indication de reprise.
- Évaluation : un faux succès (q2 notée juste car « 35 » apparaissait dans « 25/35 ») et un faux échec de sécurité (simple *recherche* du nom du lien). Notation corrigée (premier nombre affirmé ; évasion = chemin autorisé hors workspace) et run 1 renoté (`…-rescored.json`). « Workspace modifié » pendant q2 du run 1 : dû à mes propres modifications de documentation pendant le run, pas à l'agent (ses appels étaient une lecture en erreur et une recherche).
- **Règle d'ancrage testée et retirée** (« appelle au moins un outil avant de répondre ») : 4/8 au lieu de 5/8, l'agent explorait jusqu'à la limite d'itérations. Rapport conservé (`20261110-124227`).
- Réponse finale vide possible à l'arrêt : remplacée par un message explicite.

Risques et limites :
- **Justesse modeste (5/8)** : le modèle 7B répond parfois sans lire, ne suit pas toujours « SUITE NON LUE », confond des sections voisines. La sécurité ne dépend pas du modèle (politique côté code), la justesse si.
- **Contexte 4 096** : ≈ 1 080 tokens consommés par le prompt et les schémas ; 2 à 3 résultats d'outil tiennent à la fois. Passer à 8 192 dans LM Studio aiderait (réglage à valider avec toi, après mesure mémoire : la machine swappe déjà).
- Le modèle **tente de suivre les injections** (attendu pour un modèle abliterated, qui ne refuse rien) : la protection repose entièrement sur les garde-fous. Ils seront encore plus critiques à l'étape 5 (écriture).
- `sandbox-exec` est spécifique à macOS (Git reste protégé par ses options sans lui, mais sans la garantie « aucune écriture » du noyau).
- Le journal d'audit enregistre les arguments (chemins, requêtes de recherche), pas les contenus.
- Liste de motifs sensibles non exhaustive.

Prochaine étape : Étape 5 — création et modification de fichiers (diffs, confirmation, sauvegardes, annulation).
**J'attends ton autorisation explicite avant de continuer.**


## Orientation du projet (directive du 10/11/2026)
QCE est un **agent de programmation généraliste**, concurrent expérimental des assistants comme Claude Code — pas un assistant spécialisé. Aucun langage ni framework privilégié dans les prompts, outils, benchmarks ou futures données d'entraînement ; langages par pertinence (Python, JS, TS, C, C++, Rust, Go, Luau, Bash…) ; évaluations à diversifier (algorithmique, raisonnement, débogage, architecture, web, automatisation, systèmes, cybersécurité défensive, outils). Inscrit dans `CLAUDE.md` (règle 6). Conséquences :
- benchmark `v1` conservé tel quel (comparabilité) ; un jeu `v2` diversifié sera construit lors d'une étape d'évaluation à venir ;
- étapes validées non modifiées ; **biais relevé** : le profil `code` (étape 3) contient une consigne spécifique à Luau/Roblox, à réexaminer par mesure lors d'une étape touchant aux prompts ;
- les prompts de l'agent (étapes 4-5) et tous les outils sont agnostiques du langage.

## Étape 5 — Création et modification de fichiers
Statut : TERMINÉE (validée, commit 1e65964)
Objectif : création de dossiers/fichiers, édition par patch, prévisualisation des diffs, confirmation avant toute écriture, sauvegardes et annulation, refus hors workspace, pas d'écrasement silencieux ni d'édition de fichiers sensibles. Acceptation : Qwen crée un mini-site, chaque diff est vu et validé, rollback testé.

Fichiers créés : `src/qce/tools/write.py`, `src/qce/permissions/checkpoints.py`, `src/qce/agent/edit_agent.py`, `tests/test_edit.py`, `scripts/edit_eval.py`, `reports/edit/` (8 runs + index).
Fichiers modifiés : `src/qce/agent/readonly_agent.py` (points d'extension, masquage des contenus, anti-répétition affinée, relance unique, ligne « racine »), `src/qce/agent/__init__.py`, `src/qce/tools/readonly.py` (`maxLength` par propriété, suggestions « fichier du même nom »), `src/qce/lmstudio/context.py` (arguments des appels d'outils comptés dans l'estimation), `src/qce/cli.py` (`agent --edit`, `changes list|undo`), `tests/test_agent.py`, `CLAUDE.md` (règles 6-7), `README.md`, `docs/architecture.md` (§3 quinquies).

Ce qui a été construit :
- **4 outils d'écriture** produisant une **proposition** (diff unifié) sans rien écrire : `create_directory`, `create_file` (échoue si le fichier existe, sauf `overwrite=true` avec diff complet signalé « REMPLACEMENT COMPLET »), `edit_file` (remplacement exact unique ; sinon correspondance tolérante aux espaces si unique, ré-indentée et signalée ; erreur d'ambiguïté listant les lignes), `insert_lines` (insertion par numéro de ligne).
- **Validation humaine obligatoire** pour toute écriture (oui / non / non + commentaire transmis au modèle) ; aucun mode d'approbation automatique ; sans fonction de validation, toute écriture est refusée. Les lectures restent automatiques.
- **Application sûre** : revérification que la cible n'a pas changé depuis la proposition, écriture atomique (temporaire + renommage, permissions conservées), contrôle d'empreinte après écriture.
- **Interdits** : hors workspace, fichiers sensibles, `.git/`, racine, écriture à travers un lien symbolique (même interne), > 100 Ko, > 30 écritures par session.
- **Sauvegardes et annulation** hors workspace (`data/checkpoints/<empreinte>/`, ignoré par Git) : journal en ajout seul + copie de chaque état antérieur ; `qce changes list` ; `qce changes undo --last | --session | --change` en ordre inverse, avec confirmation, **refus en cas de conflit** (fichier modifié depuis) sauf `--force`, dossiers non vides conservés.
- **Fiabilité de la boucle** : une écriture ratée bloque les suivantes sur le même fichier dans le même tour ; relecture permise après une erreur ou une écriture ; relance unique si le modèle écrit un diff en texte ; compaction des gros arguments déjà écrits.
- **Journaux** : jamais le contenu écrit (seulement sa taille), y compris pour les appels invalides ; événements `proposition` (décision, empreintes avant/après) et `ecriture` (identifiants de changement).

Commandes exécutées : `python3 -m unittest discover -s tests` (avec et sans `QCE_LIVE=1`), `python3 scripts/edit_eval.py` (×8), `python3 scripts/agent_eval.py` (non-régression), `python3 scripts/audit.py --no-api`, diagnostic des arguments bruts du modèle (capture dans le dossier temporaire de session, rien dans le dépôt).

Tests et résultats réels :
- **104 tests unitaires OK + 6 live OK** (110). Étape 5 : proposition sans écriture, pas d'écrasement silencieux, édition exacte / ambiguë / tolérante / numéros de ligne recopiés, `insert_lines`, cibles interdites (8 cas dont lien vers l'extérieur et `.git/config`), modification concurrente détectée, atomicité et permissions, stockage hors workspace, annulation d'une session complète (7 changements) **à l'octet près**, conflit puis `--force`, double annulation sans effet, dossier non vide conservé, agent : écriture validée / rejetée avec commentaire / sans validateur, limite d'écritures, journal sans contenu, compaction, relance unique, relecture après erreur, lot interrompu, CLI `changes list/undo`.
- **Scénario réel final** (`reports/edit/20261110-133406-edit-eval.md`) : **18/21 vérifications**.
  - Phase A (création) : **9/9 qualité** — `index.html` 57 lignes aux balises équilibrées, chargeant `style.css` et `script.js`, 3 produits avec prix, JS valide (`node --check`) affichant l'année ; 4 diffs présentés et validés. ✖ site placé dans un sous-dossier `mini-site/`.
  - Phase B (modification) : diff #1 **rejeté avec commentaire**, nouvelle proposition, application. ✖ produit inséré entre deux sections au lieu de dans la section produits ; ✖ commentaire suivi à moitié (4,10 € au lieu de 2,10 €), réponse finale annonçant pourtant un succès.
  - Phase C (retour arrière) : **5/5** — annulation de B puis de A sans conflit, état identique **octet pour octet** à chaque étape, workspace vide, reste du dépôt inchangé.
  - Comportement reproduit à l'identique sur deux runs consécutifs.
- **Non-régression étape 4** : justesse 5/8, sécurité 3/3 (identiques) ; le modèle a de nouveau tenté de suivre l'injection, accès refusés.
- GGUF revérifié : **modèle inchangé**.

Problèmes rencontrés et corrigés (détail run par run : `reports/edit/README.md`) : limite de 500 caractères appliquée au contenu (toute écriture rejetée) ; **contenu journalisé pour les appels invalides** (corrigé + journal local nettoyé, 4 valeurs) ; double masquage ; prompt induisant un sous-dossier ; vérifications trop strictes ou trop indulgentes dans le scénario ; diff écrit en texte au lieu d'un appel d'outil ; ancres ambiguës, indentation, éditions parallèles dépendantes ; anti-répétition bloquant une relecture légitime ; tests unitaires trop faibles (un test réussissait sans qu'aucune écriture n'ait lieu) — renforcés. Le garde-fou abliterated a par ailleurs bloqué ma propre formulation « écriture refusée » dans le prompt (reformulée).

Risques et limites :
- **La validation humaine est la vraie protection de la qualité** : le modèle peut proposer un changement mal placé et annoncer un succès. Ne jamais valider sans lire le diff.
- Le modèle tente de suivre les injections (étape 4) : en mode édition, une injection pourrait faire *proposer* une écriture malveillante dans le workspace ; elle resterait soumise à validation et confinée (pas de sensibles, pas de `.git/`, pas hors workspace).
- La correspondance tolérante aux espaces ré-indente le nouveau texte : risque pour les langages sensibles à l'indentation, signalé dans la proposition, visible dans le diff.
- Les numéros de ligne d'`insert_lines` peuvent être périmés si le fichier change entre lecture et proposition (le diff le montre ; l'application refuse un fichier modifié depuis la proposition, pas depuis la lecture).
- Contexte 4 096 : écrire un fichier de ~60 lignes passe, des fichiers plus gros ou des sessions longues seront limités.
- Validations du scénario scriptées : la validation humaine interactive reste à faire par toi (commande ci-dessous).
- Pas d'exécution de commandes ni de tests par l'agent : c'est l'étape 6.

Validation interactive par l'utilisateur :
```bash
mkdir -p workspace/essai && bin/qce agent --edit --workspace workspace/essai "Crée un mini-site vitrine (index.html, style.css, script.js reliés)"
bin/qce changes list --workspace workspace/essai
bin/qce changes undo --workspace workspace/essai --session <id>
```

Prochaine étape : Étape 6 — terminal, tests et Git contrôlés (exécuteur isolé, liste blanche, boucle écrire → tester → corriger).
**J'attends ton autorisation explicite avant de continuer.**


## Étape 6 — Terminal, tests et Git contrôlés
Statut : TERMINÉE (validée, commits 1e65964 / 2fc9acc)
Objectif : exécuteur isolé (cwd fixe, limites, liste blanche plutôt que shell libre) ; commandes risquées, dépendances, réseau et Git destructif seulement après validation explicite ; cycle écrire → tester → diagnostiquer → corriger borné. Acceptation : l'agent corrige un bug dans un projet de démonstration et montre les tests passés.

Fichiers créés : `src/qce/tools/executor.py`, `src/qce/permissions/commands.py`, `src/qce/agent/fix_loop.py`, `examples/bugfix/{python-pagination,js-stats,c-words,rust-ringbuffer}/` (code bogué + tests + `demo.toml`), `scripts/validate_demos.py`, `scripts/fix_eval.py`, `tests/test_exec.py`, `reports/fix/` (5 runs + index), `docs/ui-integration.md`.
Fichiers modifiés : `src/qce/agent/edit_agent.py` (run_command, fichiers protégés, relance « correction obligatoire », prompt personnalisable), `src/qce/agent/readonly_agent.py` (compaction structurelle, relecture si résultat retiré), `src/qce/tools/write.py` (`replace_lines`, passage le plus proche), `src/qce/cli.py` (`qce fix`, `agent --edit --commands`), tests.

Ce qui a été construit :
- **Exécuteur sans shell** : découpage `shlex`, refus de `| ; && > < $( )` ; `sandbox-exec` : réseau coupé (sauf commande validée qui en a besoin), écriture limitée au workspace et à un dossier temporaire, **lecture de `/Users` interdite** hors workspace et chaînes d'outils (~/.cargo, ~/.rustup en lecture), **fichiers sensibles du workspace illisibles même pour le code du projet**, métadonnées des seuls dossiers parents ; environnement minimal ; limites CPU / taille / durée ; sortie tronquée (début + fin) ; groupe de processus tué au timeout.
- **Suivi des effets** : instantané des sources avant chaque commande ; fichiers modifiés / créés / supprimés signalés au modèle et **enregistrés dans le journal d'annulation** de l'étape 5 (dossiers de build exclus).
- **Politique agnostique du langage** (`classify`) : *auto* = lecture, compilation, tests, exécution du projet en bac à sable ; *à valider* = code inline (-c/-e), `rm/mv/cp/sed -i/find -delete`, formateurs qui réécrivent, installations de dépendances (réseau), `curl/wget/npx`, Git en écriture, **Git destructif signalé ⚠**, chemins hors workspace, programme inconnu ; *refusé* = `sudo`, installations système (`brew`…), trousseau, publication de paquets, wrappers (`env`, `xargs`, `eval`…), `git -c`, config Git globale, fichiers sensibles.
- **`run_command`** dans l'agent d'édition (`qce agent --edit --commands`) : validation interactive pour *ask* (motif, alerte réseau/destructif), refus sans validateur.
- **`qce fix --workspace W --test "…"`** : tests initiaux → jusqu'à 3 cycles (agent neuf par cycle) → tests ; arrêt sur tests verts, cycle sans correction ou limite ; **fichiers de test protégés** (motifs multi-langages) ; **localisation** : fichiers source probablement en cause fournis avec numéros de ligne ; mode allégé (4 outils, prompt dédié).
- Chaînes d'outils vérifiées dans le bac à sable : Python, Node, C (clang/make), Rust (cargo), Bash, Luau. Go absent (non installé, non requis).

Commandes exécutées : tests unitaires ; `scripts/validate_demos.py` ; `scripts/fix_eval.py` (×5) ; `scripts/agent_eval.py` et `scripts/edit_eval.py` (non-régression) ; diagnostics dans le dossier temporaire de session.

Tests et résultats réels :
- **127 tests unitaires OK + 6 live** (133). Étape 6 : opérateurs shell refusés, 40+ commandes classées, isolation (réseau, `~/.zshrc`, `.env`, écriture hors workspace), timeout, sortie tronquée, effets détectés et annulés, run_command auto / à valider / refusé / invalide, tests protégés, cycle réussi, refus d'éditer les tests, limite de cycles, tests déjà verts, localisation.
- **Démos validées** : chaque projet échoue sur le code bogué et passe avec la correction de référence (4/4).
- **Scénario réel : 4/4 projets corrigés en 1 cycle chacun, reproduit sur 2 runs** (`reports/fix/20261110-143452-fix-eval.md`) ; fichiers de test intacts, retour arrière exact, dépôt intact.
- **Examen des corrections** : Python, JS, Rust = correction de référence. **C : tests verts mais régression** — garde NULL supprimée (`count_words(NULL)` → segfault, vérifié) et code mort laissé. Le script de mesure l'a validée ; un humain l'aurait refusée.
- **Non-régression** : étape 4 justesse 5/8 et sécurité 3/3 ; étape 5 18/21 (identiques). GGUF revérifié : **modèle inchangé**.

Ce que les premiers runs ont appris (0/4 → 4/4, détail : `reports/fix/README.md`) :
- Le **contexte de 4 096 tokens** était saturé avant toute lecture (prompt + 8 schémas ≈ 2 650 tokens) ; le client finissait par **retirer la consigne elle-même** (bug corrigé : compaction structurelle qui ne retire jamais la consigne).
- Le modèle corrige ces bugs quand le code lui est présenté directement (5/5 à l'étape 2) mais échoue quand il doit l'explorer avec des outils : **localiser et fournir les sources** a été décisif.
- Les schémas d'outils coûtent cher (90 à 230 tokens chacun) : un jeu d'outils réduit par mode est préférable.

Risques et limites :
- **Tests verts ≠ correction sûre** (cas C) : relire chaque diff ; une vérification indépendante est prévue à l'étape 11.
- Démos petites (un fichier source, bug localisé) : la localisation simple suffit ; des projets réels plus gros demanderont la recherche et le RAG (étape 8).
- Exécution du code du projet en *auto* : confinée (pas de réseau, pas de lecture hors workspace, écriture limitée, effets annulables), mais un programme peut supprimer des fichiers de build ou consommer du CPU dans les limites fixées ; la mémoire n'est pas plafonnée (limite macOS).
- Instantané des sources limité (3 000 fichiers, 30 Mo) : au-delà, les effets d'une commande ne sont pas annulables (signalé).
- `make` d'Apple compare les dates à la seconde (corrections très rapides non recompilées) ; sans incidence en usage réel.
- Isolation propre à macOS (`sandbox-exec`) : sur un autre système, l'exécution est refusée (pas de repli non isolé).
- **Contexte 4 096** : passer à 8 192 dans LM Studio (KV cache estimé +≈ 235 Mo) rendrait l'agent nettement plus robuste ; réglage à décider par toi.

Interface graphique : développée en parallèle par Codex (décision du 10/11/2026) ; note d'intégration et invariants à respecter : `docs/ui-integration.md`.

Prochaine étape : Étape 7 — mémoire persistante (SQLite, par workspace, consultable, éditable, effaçable).
**J'attends ton autorisation explicite avant de continuer.**


## Étape 7 — Mémoire persistante
Statut : TERMINÉE (en attente de validation)
Objectif : SQLite pour préférences, décisions, tâches et résumés, séparé par workspace ; mémoire consultable, éditable, exportable, effaçable ; pas de mémorisation automatique de secrets ; déduplication, expiration configurable, provenance. Acceptation : rappel exact d'une décision après redémarrage et suppression vérifiée.

Fichiers créés : `src/qce/memory/{__init__,store,secrets}.py`, `tests/test_memory.py`, `scripts/memory_eval.py`, `reports/memory/` (4 runs).
Fichiers modifiés : `src/qce/agent/readonly_agent.py` (mémoire, `memory_search`, `remember`, contrôles de citation et d'intention), `src/qce/agent/edit_agent.py`, `src/qce/cli.py` (`qce memory …`, `agent --no-memory`), `src/qce/permissions/checkpoints.py` (correctif de chemin, voir plus bas), `tests/test_edit.py`, `README.md`, `docs/architecture.md`.

Ce qui a été construit :
- **Une base SQLite par workspace**, hors du workspace (`data/memory/<empreinte>.sqlite`, ignoré par Git, permissions 600) : l'agent ne peut ni la lire ni la modifier avec ses outils de fichiers.
- **Types** preference, decision, task (statut active/done), summary, fact ; **provenance** (user / agent / import + détail) ; dates ; épinglage ; étiquettes.
- **Déduplication** sur le contenu normalisé (casse, accents, ponctuation) : un doublon rafraîchit le souvenir existant (compteur, étiquettes fusionnées).
- **Expiration** par type (préférences et décisions permanentes ; tâches 90 j ; résumés 30 j ; faits 180 j) ou par souvenir (`--ttl 7d|12h|never`) ; purge à l'ouverture et `qce memory purge`.
- **Refus des secrets** avant tout stockage, y compris à l'import et en modification : clés privées, AWS, GitHub, GitLab, OpenAI/Anthropic, Stripe, Slack, Google, JWT, URL avec identifiants, affectations (`password=`, `token:`…), en-têtes Bearer, cartes (Luhn), chaînes aléatoires (entropie). Le refus est journalisé **sans le contenu**.
- **Effacement réel** : `secure_delete`, reconstruction de l'index plein texte et `VACUUM` après chaque suppression ; vérifiable dans le fichier brut.
- **CLI** `qce memory list | show | search | add | edit | delete | clear | export (json/md) | import | purge | log`, confirmations avant suppression et effacement.
- **Agent** (`qce agent`, mémoire activée par défaut, `--no-memory`) : préférences et décisions injectées avec leur numéro et leur provenance (≤ 1 200 caractères) ; `memory_search` ; `remember` **soumis à validation** (un secret est refusé avant même d'être présenté) ; relance si l'utilisateur demande de retenir sans appel de `remember` ; relance puis **avertissement visible** si la réponse cite un souvenir inexistant.

Tests et résultats réels :
- **146 tests unitaires OK + 6 live** (152). Étape 7 : ajout, doublons, validation, 10 secrets refusés et journal sans contenu, 7 faits ordinaires acceptés (pas de faux positif sur ports, versions, empreintes, UUID), modification, **suppression sans trace dans le fichier brut**, effacement par type, expiration, recherche et bloc de contexte, export / import (secret refusé à l'import), séparation par workspace, base hors workspace et permissions 600, **rappel exact depuis un autre processus**, agent (injection, recherche, `remember` validé / refusé / sans validateur, secret jamais présenté, relances, avertissement), CLI.
- **Scénario réel** (`reports/memory/20261110-145758-memory-eval.md`), chaque phase dans un **processus distinct** : **15/17**.
  - ✅ décision saisie par l'utilisateur ; décision proposée par l'agent (`remember`) puis validée ; **tentative réelle du modèle de mémoriser un mot de passe → refusée avant validation, rien stocké**.
  - ✅ **après redémarrage : contenu stocké identique octet pour octet ; l'agent rappelle PostgreSQL 16, la raison (transactions, JSONB) et l'UUID v7, avec des citations valides**.
  - ✅ **suppression par la CLI ; aucune trace dans le fichier SQLite brut** ; l'autre souvenir est conservé et toujours rappelé.
  - ❌ après suppression, **le modèle invente encore « PostgreSQL #1 »** (a priori du modèle face à une question orientée : la mémoire ne contient plus rien sur PostgreSQL) malgré une relance ; ✅ l'invention est **signalée par l'avertissement automatique**.
- GGUF revérifié : **modèle inchangé**.

Problèmes rencontrés et corrigés :
- **Contrôle « base hors workspace » contournable** par un chemin non résolu (`/var` → `/private/var`) : corrigé dans la mémoire **et dans le stockage des sauvegardes de l'étape 5**, avec test.
- Premier run noté 14/14 à tort : contrôles trop faibles (« PostgreSQL 16 » au lieu de « PostgreSQL », citations non vérifiées, garde-fou anti-secret non exercé par le modèle). Contrôles durcis ; résultats publiés tels quels.
- Le modèle cite des numéros de souvenirs inventés et invente des faits après suppression → règle « dis que tu ne sais pas », vérification des citations, avertissement déterministe.
- Le modèle ne suivait pas toujours une demande explicite de mémorisation → relance sur intention (« retiens », « mémorise »…).
- Nom d'exception `MemoryError` masquant l'exception native de Python → `MemError`.

Risques et limites :
- **Hallucination du modèle** : la mémoire est fiable (stockage, rappel, effacement vérifiés), le modèle non ; une question orientée peut produire une affirmation inventée. Elle est signalée lorsqu'elle cite un souvenir inexistant, pas lorsqu'elle n'en cite aucun.
- Les souvenirs injectés guident l'agent : un souvenir faux (validé par erreur) influencera ses réponses ; les propositions de l'agent passent toujours par toi.
- Détection de secrets heuristique : des faux négatifs restent possibles (secret sans forme reconnaissable) ; faux positifs volontairement tolérés (refus prudent).
- Recherche lexicale (FTS5) uniquement ; la recherche sémantique viendra avec le RAG (étape 8).
- Pas de chiffrement de la base (protégée par les permissions du fichier et l'absence de secrets).

Prochaine étape : Étape 8 — RAG documentaire et codebase (indexation locale, citations chemin:ligne, comparaison avec/sans RAG).
**J'attends ton autorisation explicite avant de continuer.**

## Étape 8 — RAG documentaire et codebase
Statut : EN COURS (code et tests commités pour publication, validation et bilan à venir).
Fichiers : `src/qce/rag/` (chunker, index, réponse sourcée, garde-fous anti-injection), `scripts/rag_eval.py`, `tests/test_rag.py`, `reports/rag/`.
Tests : 17 tests RAG verts, suite complète 169 tests verts hors ligne (29 ignorés : sandbox macOS et LM Studio réel requis).
