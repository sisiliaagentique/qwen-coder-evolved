# Étape 5 — historique des runs du scénario réel (`scripts/edit_eval.py`)

Chaque run a révélé un défaut, corrigé avant le suivant. Le run faisant foi est le dernier.
Les validations sont scriptées pour la mesure (diff #1 de la phase B rejeté avec commentaire, le reste validé).

| Run | Score | Cause principale | Correctif |
|---|---|---|---|
| `125928` | 6/19 | limite de 500 caractères héritée de l'étape 4 appliquée au contenu des fichiers → toute écriture rejetée ; contenu des appels invalides affiché et journalisé | `maxLength` par propriété ; masquage du contenu pour tous les événements |
| `130318` | 6/19 | sous-dossier au nom du workspace (prompt) ; vérifications cherchant à la racine ; double masquage | prompt sans nom de projet ; localisation du site ; masquage idempotent |
| `130534` | 14/20 | contrôle des prix trop strict (« 5€ ») ; phase B : fichier cherché à la racine, abandon | contrôle corrigé ; suggestions « fichier du même nom » dans les erreurs |
| `130731` | 15/20 | phase B : diff écrit en texte au lieu d'appeler l'outil | prompt « écrire = appeler un outil » + relance unique |
| `130943` | 15/20 | `old_text` ambigu / indentation différente ; relecture bloquée comme répétition | correspondance tolérante aux espaces ; relecture permise après erreur |
| `131308` | 15/20 | 2 éditions en parallèle, la 2e ancrée sur le texte de la 1re | `insert_lines` ; erreur d'ambiguïté avec numéros de ligne ; lot interrompu sur échec |
| `133107` | 18/20 | — (vérification de placement absente : faux succès) | contrôle « produit DANS la section » |
| **`133406`** | **18/21** | **run final, code livré** | — |

Échecs restants du run final (qualité du modèle, mécanique hors de cause) : site créé dans un sous-dossier
`mini-site/` ; produit inséré entre deux sections au lieu de dans la section produits ; commentaire du rejet suivi à
moitié (prix 4,10 € au lieu de 2,10 €) alors que la réponse finale annonce un succès. Un humain aurait rejeté ce diff :
c'est le rôle de la validation obligatoire.
