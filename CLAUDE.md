# Règles pour Claude Code sur ce dépôt

1. **Préserver l'aspect abliterated, impérativement.** Ne jamais modifier, réécrire, requantifier ou fusionner le GGUF de `config/model.lock.json`. Toute adaptation des poids passe par un adaptateur séparé, désactivable, évalué sur le maintien du comportement abliterated.
2. Une seule étape de la feuille de route à la fois ; à la fin : tests, bilan, mise à jour de `PROGRESS.md`, puis STOP jusqu'à « Passe à l'étape suivante ».
3. Local d'abord : confirmation avant tout réseau, téléchargement volumineux, installation système ou API payante.
4. Garde-fous d'exécution toujours actifs (sandbox `workspace/`, liste blanche, journal d'audit), quel que soit le modèle.
5. Ne jamais annoncer un résultat non testé. Disque contraint (≈28 Go libres) : pas de copie de poids.
