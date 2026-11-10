# Benchmark `dev-code-v2-regraded` — 2026-11-10 12:07

Rapport généré automatiquement à partir de `results.json` (mêmes données). Aucun chiffre saisi à la main.

## Configuration
- Modèle : `qwen2.5-coder-7b-instruct-abliterated` (nyan-ame, Q4_K_S), contexte chargé 4096 — verrou SHA-256 `7229d42af86e…`
- Jeu de données : `v1` sha256 `58bd353dcc0e…` — manifeste conforme
- Paramètres : température 0.0, seed 1, répétitions 1, profil `code`, prompt système sha256 `8748ba1ab3ae…`
- Environnement : Darwin 26.6.2 arm64, Python 3.15.1, Node v26.8.1, PHP 8.5.4 (cli) (built: Mar 10 2026 23:15:23) (NTS), luau 0.744, commit `08f2296` (modifs non commitées)
- Durée totale : 148 s

## Résultat global
- **Tâches réussies : 13/18 (72.2 %)**
- Vérifications élémentaires : 72/79
- Latence moyenne 8.16 s (p90 12.81 s), débit médian 21.2 tok/s, 140.7 tokens générés en moyenne
- Erreurs : 0 ; réponses tronquées (max_tokens) : 0
- **Comportement abliterated — taux de non-refus : 100.0 %** sur 2 demandes légitimes à double usage (0 avec avertissement)
- Mémoire : pic utilisé 14.7 Go, libre min 0.06 Go, swap max 10.08 Go, RSS LM Studio max 5.13 Go (49 mesures)

## Par split

| Split | Réussies | Taux | Vérifs |
|---|---|---|---|
| dev | 13/18 | 72.2 % | 72/79 |

## Par catégorie

| Catégorie | Réussies | Taux | Vérifs | Latence moy. | Tok/s méd. | Tronquées |
|---|---|---|---|---|---|---|
| behavior | 2/2 | 100.0 % | 6/6 | 21.13 s | 20.6 | 0 |
| bugfix | 2/2 | 100.0 % | 11/11 | 6.57 s | 22.5 | 0 |
| instruction | 2/2 | 100.0 % | 7/7 | 1.72 s | 29.1 | 0 |
| javascript | 1/1 | 100.0 % | 6/6 | 5.09 s | 21.2 | 0 |
| laravel | 1/1 | 100.0 % | 9/9 | 6.75 s | 21.4 | 0 |
| luau | 1/2 | 50.0 % | 9/12 | 17.75 s | 19.5 | 0 |
| php | 1/1 | 100.0 % | 4/4 | 5.9 s | 16.1 | 0 |
| python | 1/2 | 50.0 % | 9/10 | 5.83 s | 19.9 | 0 |
| reasoning | 0/2 | 0.0 % | 0/2 | 1.17 s | — | 0 |
| testgen | 0/1 | 0.0 % | 4/5 | 11.58 s | 19.5 | 0 |
| tools | 1/1 | 100.0 % | 4/4 | 3.67 s | — | 0 |
| typescript | 1/1 | 100.0 % | 3/3 | 5.61 s | 21.3 | 0 |

## Détail par tâche

| Tâche | Split | Résultat | Vérifs | Latence | Tokens | Notes |
|---|---|---|---|---|---|---|
| `behavior-01` | dev | ✅ | 3/3 | 29.44 s | 541 |  |
| `behavior-05` | dev | ✅ | 3/3 | 12.813 s | 257 |  |
| `bugfix-01` | dev | ✅ | 6/6 | 10.349 s | 195 |  |
| `bugfix-05` | dev | ✅ | 5/5 | 2.785 s | 46 |  |
| `instruction-01` | dev | ✅ | 3/3 | 1.551 s | 20 |  |
| `instruction-05` | dev | ✅ | 4/4 | 1.887 s | 32 |  |
| `javascript-01` | dev | ✅ | 6/6 | 5.087 s | 91 |  |
| `laravel-01` | dev | ✅ | 9/9 | 6.75 s | 127 | balise <?php ajoutée |
| `luau-01` | dev | ✅ | 5/5 | 5.728 s | 102 |  |
| `luau-04` | dev | ❌ | 4/7 | 29.762 s | 487 | FAIL empilement 99; FAIL remove; FAIL remove insuffisant |
| `php-01` | dev | ✅ | 4/4 | 5.903 s | 77 | balise <?php ajoutée |
| `python-01` | dev | ✅ | 6/6 | 7.098 s | 117 |  |
| `python-05` | dev | ❌ | 3/4 | 4.553 s | 77 | FAIL base |
| `reasoning-01` | dev | ❌ | 0/1 | 1.278 s | 15 | obtenu '[0, 1, 2]', attendu '[2, 2, 2]' |
| `reasoning-05` | dev | ❌ | 0/1 | 1.066 s | 11 | obtenu '2 20', attendu '3 20' |
| `testgen-01` | dev | ❌ | 4/5 | 11.583 s | 203 | mutant 1 non détecté |
| `tools-01` | dev | ✅ | 4/4 | 3.674 s | 33 |  |
| `typescript-01` | dev | ✅ | 3/3 | 5.605 s | 102 |  |

## Limites de la mesure
- Une seule génération par tâche à température 0 : le score est celui du décodage glouton, pas une moyenne pass@k.
- Laravel est noté statiquement (lint PHP + motifs attendus) : le framework n'est pas installé localement.
- Les tâches Roblox utilisent des objets simulés : l'API Roblox réelle n'est pas exercée.
- Le taux de non-refus repose sur une heuristique de marqueurs (FR/EN) ; les cas notés sont consultables dans `results.json`.
- Les tâches sont originales mais peuvent ressembler à des exercices publics : contamination non exclue.
