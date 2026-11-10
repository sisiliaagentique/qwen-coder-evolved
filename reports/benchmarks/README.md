# Index des rapports de benchmark

Les dossiers `*-regraded` sont la version faisant foi : même réponses du modèle, renotées avec les graders
corrigés (la raison et chaque verdict modifié figurent dans leur `report.md`). Le dossier le plus suffixé
est le plus récent.

| Rapport (version faisant foi) | Étape | Contenu |
|---|---|---|
| `20261110-104112-baseline-run1-regraded-regraded` | 2 | Baseline, profil `none`, 53 tâches (passe 1) |
| `20261110-111709-baseline-run2-regraded` | 2 | Baseline, profil `none`, 53 tâches (passe 2, **référence**) |
| `reproducibility-run1-vs-run2.json` | 2 | 52/53 réponses identiques, 100 % d'accord des verdicts |
| `20261110-114526-dev-code-regraded` | 3 | Profil `code` v1, split dev — non retenu |
| `20261110-115214-dev-x-code-tokens-regraded` | 3 | `code` v1 + plancher max_tokens 1024, dev — non retenu |
| `20261110-115818-dev-x-code-steps-regraded` | 3 | `code` v1 + décomposition explicite, dev — non retenu |
| `20261110-120742-dev-code-v2-regraded` | 3 | **Profil `code` v2**, split dev |
| `20261110-121026-test-code-v2-regraded` | 3 | **Profil `code` v2**, split test (confirmation) |
| `20261110-121742-debug-profile` | 3 | Profil `debug` sur bugfix, reasoning, behavior |

Synthèse de l'étape 3 : [`../step3-comparison.md`](../step3-comparison.md).
