# Règles pour Claude Code sur ce dépôt

1. **Préserver l'aspect abliterated, impérativement.** Ne jamais modifier, réécrire, requantifier ou fusionner le GGUF de `config/model.lock.json`. Toute adaptation des poids passe par un adaptateur séparé, désactivable, évalué sur le maintien du comportement abliterated.
2. Une seule étape de la feuille de route à la fois ; à la fin : tests, bilan, mise à jour de `PROGRESS.md`, puis STOP jusqu'à « Passe à l'étape suivante ».
3. Local d'abord : confirmation avant tout réseau, téléchargement volumineux, installation système ou API payante.
4. Garde-fous d'exécution toujours actifs (sandbox `workspace/`, liste blanche, journal d'audit), quel que soit le modèle.
5. Ne jamais annoncer un résultat non testé. Disque contraint (≈28 Go libres) : pas de copie de poids.
6. **QCE est un agent de programmation GÉNÉRALISTE** (concurrent expérimental des assistants comme Claude Code), pas un assistant spécialisé. Aucun langage ni framework privilégié dans les prompts système, outils, benchmarks ou données d'entraînement. Langages par pertinence : Python, JavaScript, TypeScript, C, C++, Rust, Go, Luau, Bash, puis les autres. Évaluations à diversifier : algorithmique, raisonnement, débogage, architecture, web, automatisation, systèmes, cybersécurité défensive, utilisation d'outils. Le benchmark `v1` est conservé pour la comparabilité ; les nouveaux jeux sont diversifiés. Les étapes déjà validées ne sont pas modifiées pour cette seule raison.
7. Priorité : capacités générales, autonomie, fiabilité, raisonnement — toujours mesurées, jamais affirmées.
