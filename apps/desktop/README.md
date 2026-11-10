# Qwen Coder Evolved — application desktop

UI-B est une démonstration locale de l’interface macOS. Elle démarre sur une
inspection fictive, avec un chat, une arborescence, une recherche, une vue Git
et un fil d’activité. Le journal d’audit filtre les décisions simulées. Dans les
paramètres, le scénario « Modèle indisponible » permet de tester l’état d’erreur.

Les conversations restent en mémoire jusqu’à la fermeture. La version UI-B
fonctionne avec des exemples intégrés et n’accède ni au moteur Python, ni à
LM Studio, ni à un véritable workspace. Le Markdown ignore le HTML et les
images. Les liens sont rendus en texte.

## Lancer sur macOS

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

## Vérifier

```sh
npm run build
npm run lint
npm run format:check
npx playwright install chromium
npm test
```

Le test peut utiliser un Chrome déjà installé en passant
`PLAYWRIGHT_CHROMIUM='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'`
à `npm test`. Il couvre l’envoi et l’annulation, la copie du code, l’exploration,
l’audit, le scénario indisponible, le clavier à 640 × 540, les contrôles
d’accessibilité automatisés et le rendu de Markdown hostile.

## Organisation

- `src/demo.ts` fournit les exemples et le flux simulé, séparés des composants.
- `src/types.ts` décrit les données utilisées par les vues.
- `src/SafeMarkdown.tsx` rend le contenu de l’agent et gère la copie du code.
- `src-tauri/` contient la fenêtre native et sa politique de contenu.
