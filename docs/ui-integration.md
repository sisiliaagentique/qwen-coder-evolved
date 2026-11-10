# Intégration d'une interface graphique (note pour l'étape 10)

L'interface est développée en parallèle (Codex). Elle doit s'appuyer sur les API existantes et **ne contourner
aucun garde-fou** : ceux-ci sont garantis côté code, l'interface ne fait que les présenter.

## Invariants non négociables
1. **Abliterated** : ne jamais modifier le GGUF ; aucun prompt système contenant des consignes de refus ou de
   moralisation (`qce.profiles.abliterated_violations(texte)` doit renvoyer `[]`).
2. **Écritures** : chaque `Proposal` (diff `p.diff`, résumé `p.summary`, notes `p.notes`) est montré à
   l'utilisateur et appliqué **uniquement** s'il clique « Appliquer ». Pas de bouton « tout accepter », pas
   d'approbation automatique, pas de délai qui vaudrait accord.
3. **Commandes** : niveaux décidés par `qce.permissions.commands.classify(argv, workspace)` — `auto` (bac à sable),
   `ask` (validation obligatoire : afficher `decision.reason`, alerte si `decision.network` ou `decision.destructive`),
   `deny` (jamais exécutable depuis l'interface).
4. **Local uniquement** : serveur de l'interface lié à `127.0.0.1` ; aucun appel sortant sans accord explicite ;
   `LMStudioClient` refuse déjà toute URL non locale sauf `QCE_ALLOW_NETWORK=true`.
5. **Journaux** : `logs/agent-audit.jsonl` ne contient que des métadonnées ; l'interface ne doit pas y écrire de
   contenu de fichier ni de prompt.
6. **Workspace** : choisi explicitement par l'utilisateur ; `Workspace(...)` confine tout (liens, `..`, sensibles).

## Points d'entrée
| Besoin | API |
|---|---|
| Chat | `LMStudioClient.chat_stream(messages, **params)` → `StreamDelta`… puis `ChatResult` ; profils `qce.profiles.get_profile(nom)` |
| Agent lecture seule | `ReadOnlyAgent(client, Workspace(chemin), on_event=…, audit=AuditLog(…)).run(question)` |
| Agent édition | `EditAgent(client, ws, write_approver=f(Proposal)->(bool, commentaire), executor=Executor(ws, store), command_approver=f(argv, Decision)->(bool, commentaire), store=CheckpointStore(ws.root))` |
| Correction de bugs | `run_fix(client, ws, "commande de test", write_approver, command_approver, max_cycles=3)` → `FixReport` (cycles, diffs, sortie finale) |
| Historique / annulation | `CheckpointStore(ws.root).changes()`, `.sessions()`, `.undo_session(id)`, `.undo_last()` → `UndoReport` (annulés, **conflits**) |
| Événements temps réel | callback `on_event(ToolEvent)` : `step, tool, args (contenu masqué), decision, reason, duration_s` |
| Métriques | `reports/benchmarks/*/results.json`, `reports/agent|edit|fix/*.json`, `reports/step3-comparison.md` |
| Modèle | `client.verify_model()` (verrou abliterated), `client.model_info()` |

Les callbacks d'approbation sont **synchrones** (l'agent attend la réponse) : dans une interface web, les exécuter
dans un thread de travail et bloquer sur une file/événement jusqu'au clic de l'utilisateur.
