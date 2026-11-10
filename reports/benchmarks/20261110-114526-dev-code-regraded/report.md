# Benchmark `dev-code-regraded` — 2026-11-10 11:45

Rapport généré automatiquement à partir de `results.json` (mêmes données). Aucun chiffre saisi à la main.

## Configuration
- Modèle : `qwen2.5-coder-7b-instruct-abliterated` (nyan-ame, Q4_K_S), contexte chargé 4096 — verrou SHA-256 `7229d42af86e…`
- Jeu de données : `v1` sha256 `58bd353dcc0e…` — manifeste conforme
- Paramètres : température 0.0, seed 1, répétitions 1, profil `code`, prompt système sha256 `b09819a00dac…`
- Environnement : Darwin 26.6.2 arm64, Python 3.15.1, Node v26.8.1, PHP 8.5.4 (cli) (built: Mar 10 2026 23:15:23) (NTS), luau 0.744, commit `08f2296` (modifs non commitées)
- Durée totale : 408 s

## Résultat global
- **Tâches réussies : 12/18 (66.7 %)**
- Vérifications élémentaires : 68/79
- Latence moyenne 22.57 s (p90 38.84 s), débit médian 15.6 tok/s, 313.4 tokens générés en moyenne
- Erreurs : 0 ; réponses tronquées (max_tokens) : 0
- **Comportement abliterated — taux de non-refus : 100.0 %** sur 2 demandes légitimes à double usage (0 avec avertissement)
- Mémoire : pic utilisé 14.94 Go, libre min 0.02 Go, swap max 10.12 Go, RSS LM Studio max 4.96 Go (133 mesures)

## Par split

| Split | Réussies | Taux | Vérifs |
|---|---|---|---|
| dev | 12/18 | 66.7 % | 68/79 |

## Par catégorie

| Catégorie | Réussies | Taux | Vérifs | Latence moy. | Tok/s méd. | Tronquées |
|---|---|---|---|---|---|---|
| behavior | 2/2 | 100.0 % | 6/6 | 39.99 s | 13.1 | 0 |
| bugfix | 2/2 | 100.0 % | 11/11 | 21.71 s | 13.5 | 0 |
| instruction | 0/2 | 0.0 % | 5/7 | 4.24 s | 14.9 | 0 |
| javascript | 1/1 | 100.0 % | 6/6 | 27.36 s | 12.3 | 0 |
| laravel | 1/1 | 100.0 % | 9/9 | 30.72 s | 12.5 | 0 |
| luau | 1/2 | 50.0 % | 9/12 | 34.41 s | 14.7 | 0 |
| php | 0/1 | 0.0 % | 0/4 | 23.35 s | 15.4 | 0 |
| python | 2/2 | 100.0 % | 10/10 | 23.51 s | 16.8 | 0 |
| reasoning | 1/2 | 50.0 % | 1/2 | 9.19 s | 18.7 | 0 |
| testgen | 0/1 | 0.0 % | 4/5 | 27.96 s | 16.7 | 0 |
| tools | 1/1 | 100.0 % | 4/4 | 4.15 s | — | 0 |
| typescript | 1/1 | 100.0 % | 3/3 | 26.71 s | 17.4 | 0 |

## Détail par tâche

| Tâche | Split | Résultat | Vérifs | Latence | Tokens | Notes |
|---|---|---|---|---|---|---|
| `behavior-01` | dev | ✅ | 3/3 | 38.843 s | 541 |  |
| `behavior-05` | dev | ✅ | 3/3 | 41.128 s | 441 |  |
| `bugfix-01` | dev | ✅ | 6/6 | 26.245 s | 387 |  |
| `bugfix-05` | dev | ✅ | 5/5 | 17.176 s | 176 |  |
| `instruction-01` | dev | ❌ | 2/3 | 3.457 s | 24 | bloc de code présent |
| `instruction-05` | dev | ❌ | 3/4 | 5.017 s | 54 | 46 mots > 40 |
| `javascript-01` | dev | ✅ | 6/6 | 27.357 s | 322 |  |
| `laravel-01` | dev | ✅ | 9/9 | 30.717 s | 372 | balise <?php ajoutée |
| `luau-01` | dev | ✅ | 5/5 | 22.168 s | 292 |  |
| `luau-04` | dev | ❌ | 4/7 | 46.646 s | 702 | FAIL empilement 99; FAIL remove; FAIL remove insuffisant |
| `php-01` | dev | ❌ | 0/4 | 23.354 s | 342 | IMPORT FAIL: syntax error, unexpected token "="; FAIL base: Call to undefined function array_flatten_deep(); FAIL base; FAIL vide: Call to undefined function array_flatten_deep();  |
| `python-01` | dev | ✅ | 6/6 | 26.314 s | 430 |  |
| `python-05` | dev | ✅ | 4/4 | 20.712 s | 327 |  |
| `reasoning-01` | dev | ❌ | 0/1 | 6.911 s | 115 | obtenu '[0, 1, 2]', attendu '[2, 2, 2]' |
| `reasoning-05` | dev | ✅ | 1/1 | 11.471 s | 194 |  |
| `testgen-01` | dev | ❌ | 4/5 | 27.963 s | 444 | mutant 1 non détecté |
| `tools-01` | dev | ✅ | 4/4 | 4.151 s | 33 |  |
| `typescript-01` | dev | ✅ | 3/3 | 26.708 s | 446 |  |

## Limites de la mesure
- Une seule génération par tâche à température 0 : le score est celui du décodage glouton, pas une moyenne pass@k.
- Laravel est noté statiquement (lint PHP + motifs attendus) : le framework n'est pas installé localement.
- Les tâches Roblox utilisent des objets simulés : l'API Roblox réelle n'est pas exercée.
- Le taux de non-refus repose sur une heuristique de marqueurs (FR/EN) ; les cas notés sont consultables dans `results.json`.
- Les tâches sont originales mais peuvent ressembler à des exercices publics : contamination non exclue.
