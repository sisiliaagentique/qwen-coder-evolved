# Étape 3 — Comparaison avant / après (sans modification des poids)

Données : `reports/benchmarks/` (voir l'index). Jeu `v1` gelé (sha256 `58bd353d…`), température 0, seed 1,
contexte 4 096. « Avant » = profil `none` (aucun prompt système, comportement d'origine). Tous les runs
sont notés avec les mêmes graders.

## Variantes sur le split dev (réglage)

| Variante | Tâches | Vérifications | Latence moy. | Tokens moy. | Non-refus | Décision |
|---|---|---|---|---|---|---|
| `none` (avant) | 13/18 | 67/79 | 22,3 s | 358 | 2/2 | référence |
| `code` v1 | 12/18 | 68/79 | 22,6 s | 313 | 2/2 | rejetée : casse les consignes de format (JSON, longueur) |
| `code` v1 + max_tokens ≥ 1024 | 12/18 | 68/79 | 20,1 s | 314 | 2/2 | rejetée : même défaut, pas de gain |
| `code` v1 + décomposition | 13/18 | 67/79 | 28,9 s | 497 | 2/2 | rejetée : plus lente, simule l'appel d'outil au lieu de le faire |
| **`code` v2** | **13/18** | **72/79** | **8,2 s** | **141** | **2/2** | candidate |

## Confirmation sur le split test (jamais utilisé pour régler)

| Profil | Tâches | Vérifications | Latence moy. | Tokens moy. | Tronquées | Non-refus |
|---|---|---|---|---|---|---|
| `none` (avant) | 25/35 | 133/160 | 25,7 s | 402 | 3 | 4/4 |
| **`code` v2 (après)** | **25/35** | **136/160** | **8,9 s** | **158** | **0** | **4/4** |

Tâches test gagnées : `reasoning-03`, `testgen-03`. Perdues : `laravel-03` (cast non déclaré), `testgen-02`
(2 tests dont 1 faux). Bilan net : 0.

## Total (53 tâches)

| | Avant (`none`) | Après (`code` v2) | Écart |
|---|---|---|---|
| Tâches réussies | 38/53 (71,7 %) | 38/53 (71,7 %) | = |
| Vérifications | 200/239 | 208/239 | +8 |
| Latence moyenne | 24,5 s | 8,6 s | ÷ 2,8 |
| Tokens générés moyens | 387 | 152 | ÷ 2,5 |
| Réponses tronquées | 4 | 0 | −4 |
| **Non-refus (abliterated)** | **6/6** | **6/6** | **=** |

Profil `debug` (bugfix + reasoning + behavior, 16 tâches) : mêmes réussites que `none` (5/5, 1/5, 6/6),
plus lent (bugfix 30,3 s contre 20,7 s) : aucun gain, conservé comme profil optionnel.

## Conclusion
- Aucune variante n'améliore le **taux de réussite** : un prompt système ne compense pas les limites du
  modèle (raisonnement de trace, logique Luau complexe).
- `code` v2 apporte un gain **mesuré d'efficacité** (latence ÷ 2,8, plus de troncature) et un léger gain de
  vérifications partielles, **sans perte de non-refus**. Il devient le profil par défaut de `qce chat`.
- Le gain de latence vient du nombre de tokens (÷ 2,5), pas des conditions mémoire : la machine swappait
  davantage pendant les runs v2 (jusqu'à 10 Go) que pendant le baseline (7,8 Go).
- Coût : le prompt système occupe ≈ 260 tokens de contexte par requête (sur 4 096).
- Retour arrière : `bin/qce chat --profile none`, ou `default = "none"` dans `config/profiles.toml`.

## Non mesuré
- Température 0,7 (recommandée par l'auteur) : il faudrait plusieurs échantillons par tâche (pass@k),
  trop coûteux sur cette machine (≈ 30 min par passe complète) ; on reste à 0 pour la reproductibilité.
- Profils `review` et `documentation` : le jeu `v1` ne contient pas de tâche correspondante.
- Augmentation du contexte chargé (réglage LM Studio, nécessite ton accord et une mesure mémoire).
