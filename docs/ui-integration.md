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

## Mode édition validée (branche `claude/mode-edition`, à relire et fusionner par Codex)

Diagnostic (13/11/2026) : l'interface n'exposait que `ReadOnlyAgent` (étape 4) ; son prompt système dit « lecture
seule », d'où la réponse « je ne peux ni créer de fichiers ni exécuter de commandes ». Le moteur (étapes 5-6) n'était
pas en cause : ses outils d'écriture et de commande n'étaient simplement pas branchés au bureau.

Extension du protocole v1 (rétrocompatible : le mode lecture est inchangé) :
- Requête : une ligne JSON terminée par `\n` ; `op: "agent"` accepte `mode: "read" | "edit"` (défaut `read`) et
  `commands: bool` (n'a d'effet qu'en édition).
- En édition, le worker émet `{"v":1,"kind":"approval","request":{id, kind:"write"|"command", summary, path, op,
  diff, notes, reason, category, network, destructive}}` puis ATTEND sur stdin
  `{"v":1,"kind":"decision","id":<même id>,"approve":true|false,"comment":"…"}`. Tout écart (canal fermé, JSON
  invalide, id différent, `approve` non booléen `true`) vaut REFUS.
- Résultat : `{answer, stop, mode, session, changes:[{id, op, path}]}` ; `op: "changes"` (historique) et
  `op: "undo", session` (annulation, conflits signalés).
- Rust : `Operation::Agent { question, mode, commands }`, `Changes`, `Undo { session }` ; stdin gardé ouvert pour
  les générations en édition ; commande `qce_decide(run_id, id, approve, comment)` ; trames `approval` relayées.
- Interface : sélecteur « Lecture seule / Édition validée » (+ « Commandes ») dans le compositeur ; panneau
  `Approval.tsx` (diff coloré ou commande avec motif, alertes réseau/destructif ; Appliquer / Refuser / Refuser et
  commenter). Arrêter la génération tue le processus : aucune demande en attente n'est appliquée.
- Protections inchangées : confinement au dossier choisi, fichiers sensibles et `.git/` interdits, commandes sans
  shell en bac à sable (réseau coupé), `sudo`/installations système/publication refusés, sauvegardes annulables.
- Tests : `apps/desktop/tests/test_worker_edit.py` (5 tests, faux serveur) ; essai réel avec Qwen documenté dans le
  message de commit. Non vérifié : rendu dans la fenêtre Tauri et tests Playwright (navigateur de test absent).
