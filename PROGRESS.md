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
Statut : TERMINÉE (validée par « étape suivante », non commitée)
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
Statut : TERMINÉE (en attente de validation)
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
