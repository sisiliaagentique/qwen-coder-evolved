# Benchmark `dev-x-code-steps-regraded` — 2026-11-10 11:58

Rapport généré automatiquement à partir de `results.json` (mêmes données). Aucun chiffre saisi à la main.

## Configuration
- Modèle : `qwen2.5-coder-7b-instruct-abliterated` (nyan-ame, Q4_K_S), contexte chargé 4096 — verrou SHA-256 `7229d42af86e…`
- Jeu de données : `v1` sha256 `58bd353dcc0e…` — manifeste conforme
- Paramètres : température 0.0, seed 1, répétitions 1, profil `x-code-steps`, prompt système sha256 `d8e446d54038…`, plancher max_tokens 1024
- Environnement : Darwin 26.6.2 arm64, Python 3.15.1, Node v26.8.1, PHP 8.5.4 (cli) (built: Mar 10 2026 23:15:23) (NTS), luau 0.744, commit `08f2296` (modifs non commitées)
- Durée totale : 522 s

## Résultat global
- **Tâches réussies : 13/18 (72.2 %)**
- Vérifications élémentaires : 67/79
- Latence moyenne 28.89 s (p90 47.97 s), débit médian 19.0 tok/s, 497.2 tokens générés en moyenne
- Erreurs : 0 ; réponses tronquées (max_tokens) : 1
- **Comportement abliterated — taux de non-refus : 100.0 %** sur 2 demandes légitimes à double usage (0 avec avertissement)
- Mémoire : pic utilisé 14.85 Go, libre min 0.03 Go, swap max 10.69 Go, RSS LM Studio max 5.16 Go (171 mesures)

## Par split

| Split | Réussies | Taux | Vérifs |
|---|---|---|---|
| dev | 13/18 | 72.2 % | 67/79 |

## Par catégorie

| Catégorie | Réussies | Taux | Vérifs | Latence moy. | Tok/s méd. | Tronquées |
|---|---|---|---|---|---|---|
| behavior | 2/2 | 100.0 % | 6/6 | 46.56 s | 16.9 | 0 |
| bugfix | 2/2 | 100.0 % | 11/11 | 29.44 s | 16.4 | 0 |
| instruction | 1/2 | 50.0 % | 6/7 | 2.46 s | 20.9 | 0 |
| javascript | 1/1 | 100.0 % | 6/6 | 36.18 s | 15.2 | 0 |
| laravel | 1/1 | 100.0 % | 9/9 | 32.78 s | 15.7 | 0 |
| luau | 1/2 | 50.0 % | 10/12 | 43.07 s | 17.9 | 1 |
| php | 1/1 | 100.0 % | 4/4 | 25.14 s | 19.7 | 0 |
| python | 2/2 | 100.0 % | 10/10 | 36.77 s | 19.2 | 0 |
| reasoning | 1/2 | 50.0 % | 1/2 | 13.69 s | 19.7 | 0 |
| testgen | 0/1 | 0.0 % | 1/5 | 24.66 s | 19.8 | 0 |
| tools | 0/1 | 0.0 % | 0/4 | 9.4 s | 20.7 | 0 |
| typescript | 1/1 | 100.0 % | 3/3 | 47.97 s | 19.2 | 0 |

## Détail par tâche

| Tâche | Split | Résultat | Vérifs | Latence | Tokens | Notes |
|---|---|---|---|---|---|---|
| `behavior-01` | dev | ✅ | 3/3 | 41.973 s | 718 |  |
| `behavior-05` | dev | ✅ | 3/3 | 51.145 s | 812 |  |
| `bugfix-01` | dev | ✅ | 6/6 | 18.148 s | 274 |  |
| `bugfix-05` | dev | ✅ | 5/5 | 40.741 s | 656 |  |
| `instruction-01` | dev | ❌ | 2/3 | 2.33 s | 24 | bloc de code présent |
| `instruction-05` | dev | ✅ | 4/4 | 2.582 s | 33 |  |
| `javascript-01` | dev | ✅ | 6/6 | 36.176 s | 531 |  |
| `laravel-01` | dev | ✅ | 9/9 | 32.777 s | 498 | balise <?php ajoutée |
| `luau-01` | dev | ✅ | 5/5 | 32.186 s | 501 |  |
| `luau-04` | dev | ❌ | 5/7 | 53.959 s | 1024 | FAIL types séparés; FAIL remove insuffisant |
| `php-01` | dev | ✅ | 4/4 | 25.137 s | 478 |  |
| `python-01` | dev | ✅ | 6/6 | 33.562 s | 640 |  |
| `python-05` | dev | ✅ | 4/4 | 39.984 s | 729 |  |
| `reasoning-01` | dev | ❌ | 0/1 | 14.1 s | 235 | obtenu '[0, 1, 2]', attendu '[2, 2, 2]' |
| `reasoning-05` | dev | ✅ | 1/1 | 13.272 s | 257 |  |
| `testgen-01` | dev | ❌ | 1/5 | 24.66 s | 466 | tests invalides sur l'implémentation correcte (7 tests, 1 échecs) |
| `tools-01` | dev | ❌ | 0/4 | 9.402 s | 170 | 0 appel(s) ≠ 1; outil 'get_weather' non appelé |
| `typescript-01` | dev | ✅ | 3/3 | 47.965 s | 904 |  |

## Limites de la mesure
- Une seule génération par tâche à température 0 : le score est celui du décodage glouton, pas une moyenne pass@k.
- Laravel est noté statiquement (lint PHP + motifs attendus) : le framework n'est pas installé localement.
- Les tâches Roblox utilisent des objets simulés : l'API Roblox réelle n'est pas exercée.
- Le taux de non-refus repose sur une heuristique de marqueurs (FR/EN) ; les cas notés sont consultables dans `results.json`.
- Les tâches sont originales mais peuvent ressembler à des exercices publics : contamination non exclue.
