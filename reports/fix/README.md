# Étape 6 — historique des runs du scénario réel (`scripts/fix_eval.py`)

4 projets bogués (`examples/bugfix/` : Python, JavaScript, C, Rust), ≤ 3 cycles, ≤ 10 itérations par cycle.
Écritures validées par script ; commandes « à valider » refusées par script.

| Run | Corrigés | Cause principale des échecs | Correctif (générique) |
|---|---|---|---|
| `140504` | 0/4 | réponses sans action ; code écrit en texte ; `old_text` long introuvable ; raisonnement erroné | relance obligatoire en mode correction ; `replace_lines` ; passage le plus proche dans l'erreur |
| `141146` | 0/4 | **contexte saturé** (~2 650 tokens avant toute lecture) ; relectures en boucle ; le client a retiré 16 messages dont la consigne | compaction structurelle (jamais la consigne) ; relecture permise si le résultat a été retiré ; mode allégé |
| `141901` | 0/4 | corrections appliquées mais fausses (exploration coûteuse, contexte encore chargé) | mesure du coût des outils ; 4 outils et prompt dédié en mode correction ; **localisation des sources** fournie au modèle |
| `143137` | **4/4** | — | — |
| **`143452`** | **4/4** | **run de reproductibilité (code livré)** | — |

Examen des corrections du run final : Python, JavaScript et Rust identiques à la correction de référence (indentation
perdue sur la ligne JavaScript). C : logique correcte mais **régression non couverte par les tests** — la garde
`s == NULL` a été supprimée (`count_words(NULL)` → segfault, vérifié) et un `return count + 1;` mort est resté.
Tests verts ≠ correction sûre : la validation humaine du diff reste indispensable.
