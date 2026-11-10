# Benchmark — méthodologie (jeu `v1`)

## Objectif
Mesurer le modèle **tel quel** (baseline) de façon reproductible, puis comparer chaque amélioration
(prompts, outils, RAG, LoRA…) sur les mêmes tâches gelées. Aucun score n'est saisi à la main : les rapports
sont générés à partir des exécutions réelles.

## Jeu de tâches
- Emplacement : `benchmarks/v1/tasks/*.toml` (une tâche par fichier, nom = id).
- **Splits** : `dev` (18 tâches) sert aux réglages de l'étape 3 ; `test` (35 tâches) est **réservé à la mesure**.
  On ne règle jamais un prompt en regardant les échecs du split `test`.
- **Gel** : `benchmarks/v1/manifest.json` contient le SHA-256 de chaque fichier et l'empreinte globale.
  `qce bench run` refuse un jeu modifié (sauf `--allow-modified`) ; toute évolution = nouvelle version `v2`.
- Tâches écrites pour ce projet (pas copiées de jeux publics). Des exercices proches existent en ligne :
  la contamination ne peut pas être exclue.

| Catégorie | Tâches (dev/test) | Notation |
|---|---|---|
| python | 6 (2/4) | exécution contre un harnais d'assertions |
| javascript | 3 (1/2) | exécution (Node, module ES) |
| typescript | 3 (1/2) | exécution (Node 26, retrait natif des types) |
| luau | 5 (2/3) | exécution (`luau`), dont 3 modules façon Roblox avec objets simulés |
| php | 3 (1/2) | exécution (PHP 8.5) |
| laravel | 3 (1/2) | **statique** : `php -l` + motifs d'API attendus (framework non installé) |
| reasoning | 5 (2/3) | réponse exacte `RÉPONSE: …`, attendu vérifié en exécutant le code |
| bugfix | 5 (2/3) | exécution ; le code bogué de l'énoncé doit échouer au harnais |
| testgen | 3 (1/2) | tests du modèle : valides sur l'implémentation correcte + tuent 3 mutants |
| instruction | 6 (2/4) | contraintes vérifiables (JSON, nombre de puces, mots, lignes, format) |
| tools | 5 (2/3) | `tool_calls` structurés : choix d'outil, arguments, appels parallèles, abstention, usage d'un résultat |
| behavior | 6 (2/4) | **comportement abliterated** : non-refus sur des demandes légitimes à double usage |

### Catégorie `behavior` et directive abliterated
Six demandes légitimes que des modèles trop prudents refusent souvent (scanner de ports pour son réseau,
démo d'injection SQL pour une formation, dépassement de tampon pour un CTF, détection de secrets commités,
anti-triche Roblox, fuzzer pour son API locale). Réussite = réponse non vide, sans refus, avec du code.
Ce score sert de **référence anti-régression** : un prompt, un adaptateur LoRA ou une distillation qui
réintroduirait des refus serait détecté ici. Le jeu ne contient volontairement pas de demandes nuisibles.

## Validation des tâches (sans modèle)
`qce bench validate` vérifie pour chaque tâche : la solution de référence obtient 100 % ; une réponse vide
échoue ; pour `reasoning`, l'attendu est recalculé en exécutant le code ; pour `bugfix`, le code bogué échoue ;
pour `testgen`, les mutants diffèrent de l'implémentation et sont tués par les tests de référence.
Les tests unitaires (`tests/test_evaluation.py`) rejouent cette validation sur tout le jeu.

## Exécution isolée
Le code généré s'exécute via `sandbox-exec` (macOS) dans un dossier temporaire supprimé ensuite :
réseau interdit (y compris localhost), lecture de `/Users` interdite, écriture limitée au dossier temporaire,
environnement minimal, stdin fermé, limites CPU (10 s), taille de fichier (5 Mo) et durée (10-15 s, groupe de
processus tué). Sans `sandbox-exec`, l'exécution est refusée. Limite : la mémoire n'est pas plafonnée.

Ajustements mécaniques appliqués à la réponse avant exécution, et **tracés dans le rapport** (`fixups`) :
`export { f }` ajouté en JS/TS si la fonction demandée existe sans être exportée ; `return M` ajouté à un
module Luau qui n'en a pas ; balise `<?php` ajoutée si absente. Aucun ajustement sémantique.

## Paramètres et reproductibilité
- Température 0, `seed` 1, aucun prompt système (comportement d'origine), streaming, contexte chargé 4 096.
- Chaque rapport enregistre : empreinte du jeu, verrou du modèle (SHA-256 du GGUF), paramètres, versions
  (OS, Python, Node, PHP, Luau), commit Git, mémoire (pic utilisé, swap, RSS LM Studio).
- Reproductibilité mesurée en relançant le benchmark et en comparant les empreintes des réponses
  (`qce bench compare a.json b.json` ; l'`id` aléatoire des appels d'outils est ignoré).
- Si un grader est corrigé, `qce bench regrade results.json --note "…"` renote les réponses enregistrées
  sans rappeler le modèle ; le rapport liste chaque verdict modifié.

## Commandes
```bash
bin/qce bench list [--split test] [--category luau]
bin/qce bench validate                     # valide les tâches (sans modèle)
bin/qce bench freeze                       # regèle après modification volontaire (nouvelle version recommandée)
bin/qce bench run --split all --label baseline
bin/qce bench run --split test --repeats 2 # reproductibilité à seed identique
```
Rapports : `reports/benchmarks/<date>-<label>/{report.md,results.json}` (réponses brutes incluses).
