# Qwen Coder Evolved — application desktop

L’application macOS se connecte au moteur Python de QCE et à LM Studio sur la
boucle locale. Démarre le serveur local de LM Studio et charge le modèle QCE
indiqué dans `config/model.lock.json`. Dans **Paramètres**, tu peux vérifier
l’état de la connexion, le profil du chat et le contexte chargé.

- **Chat simple** utilise le modèle avec une réponse progressive et un historique
  borné à la conversation ouverte.
- **Ouvrir un dossier…** active l’agent en lecture seule, l’explorateur, la recherche
  et l’état Git. L’agent traite chaque demande séparément. L’explorateur ignore
  les liens symboliques et les fichiers sensibles. Git requiert un dossier
  `.git` local au projet.
- **Journal d’audit** affiche les décisions d’outils de la session, avec filtre.
  Les conversations et le journal restent en mémoire jusqu’à la fermeture.
- **Benchmarks** affiche les totaux et la provenance des rapports QCE fournis
  avec la version.

Le Markdown ignore le HTML et les images. Les liens sont rendus en texte.
Dans un navigateur, Vite affiche la démonstration UI-B avec ses données fictives.

## Lancer sur macOS

L’app utilise Python 3.11 ou plus récent installé sur le Mac. Les emplacements
recherchés sont `/opt/homebrew/bin/python3`, `/usr/local/bin/python3` et
`/usr/bin/python3`, dans cet ordre. Le bundle contient les modules Python du
moteur, sa configuration versionnée et les rapports de benchmark.

Depuis `apps/desktop`, avec Node.js, npm, Rust et les outils en ligne de commande
de Xcode installés.

```sh
npm ci
npm run tauri dev
```

Pour produire et ouvrir le bundle de développement avec une signature locale ad hoc.

```sh
APPLE_SIGNING_IDENTITY=- CARGO_BUILD_JOBS=2 CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 \
  npm run tauri build -- --debug --bundles app -- --locked
open 'src-tauri/target/debug/bundle/macos/Qwen Coder Evolved.app'
```

Par défaut, la connexion utilise `http://127.0.0.1:1234`. Pour un autre port
local ou un serveur authentifié, lance l’app depuis un environnement contenant
`LMSTUDIO_BASE_URL` ou `LMSTUDIO_API_TOKEN`. Le pont interdit les adresses
distantes, les proxies et les redirections HTTP.

## Vérifier

```sh
npm run build
npm run lint
npm run format:check
python3 -B -m unittest discover -s tests -p test_worker.py -v
npx playwright install chromium
npm test
```

Les tests Python passent par le vrai processus du pont et un serveur de test
local. Ils couvrent le flux de chat, le verrou du modèle, les décisions de
l’agent, les refus de lecture, les limites de l’explorateur, Git et les rapports.
Les tests Playwright vérifient l’interface en mode démonstration, la navigation
clavier à 640 × 540, l’accessibilité automatisée et le rendu de Markdown hostile.
Ils peuvent utiliser un Chrome déjà installé avec
`PLAYWRIGHT_CHROMIUM='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'`.

## Pont local

`src/engine.ts` appelle les commandes Tauri. Rust conserve les dossiers choisis
dans le sélecteur natif et lance `bridge/worker.py` avec une requête JSON.
Le pont échange ses résultats en JSONL v1 et appelle les points d’entrée Python
de QCE. Les événements de l’agent transmettent le type d’outil, la décision et
la durée. Les arguments, contenus lus et réponses ne figurent pas dans l’audit.
L’arrêt de la réponse ferme le processus et sa connexion à LM Studio.
