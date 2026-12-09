# Qwen Coder Evolved — desktop app

The macOS app connects to the QCE Python engine and to LM Studio over the local
loopback. Start the LM Studio local server and load the QCE model listed in
`config/model.lock.json`. In **Settings**, you can check the connection
status, the chat profile and the loaded context.

- **Simple chat** uses the model with streamed answers and a history limited
  to the open conversation.
- **Open a folder…** turns on the read-only agent, the explorer, search
  and Git status. The agent handles each request separately. The explorer skips
  symbolic links and sensitive files. Git requires a `.git` folder local to
  the project.
- **Audit log** shows the session's tool decisions, with a filter.
  Conversations and the log stay in memory until the app closes.
- **Benchmarks** shows the totals and the source of the QCE reports shipped
  with the release.

Markdown ignores HTML and images. Links are rendered as text.
In a browser, Vite shows the UI-B demo with its sample data.

## Run on macOS

The app uses Python 3.11 or newer installed on the Mac. It looks in
`/opt/homebrew/bin/python3`, `/usr/local/bin/python3` and
`/usr/bin/python3`, in that order. The bundle contains the engine's Python
modules, its versioned configuration and the benchmark reports.

From `apps/desktop`, with Node.js, npm, Rust and the Xcode command line tools
installed:

```sh
npm ci
npm run tauri dev
```

To build and open the development bundle with a local ad hoc signature:

```sh
APPLE_SIGNING_IDENTITY=- CARGO_BUILD_JOBS=2 CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 \
  npm run tauri build -- --debug --bundles app -- --locked
open 'src-tauri/target/debug/bundle/macos/Qwen Coder Evolved.app'
```

By default, the connection uses `http://127.0.0.1:1234`. For another local
port or an authenticated server, start the app from an environment that sets
`LMSTUDIO_BASE_URL` or `LMSTUDIO_API_TOKEN`. The bridge rejects remote
addresses, proxies and HTTP redirects.

## Verify

```sh
npm run build
npm run lint
npm run format:check
python3 -B -m unittest discover -s tests -p test_worker.py -v
npx playwright install chromium
npm test
```

The Python tests go through the real bridge process and a local test
server. They cover the chat flow, the model lock, the agent's decisions,
denied reads, the explorer's limits, Git and the reports.
The Playwright tests check the interface in demo mode, keyboard navigation
at 640 × 540, automated accessibility and the rendering of hostile Markdown.
They can use an already installed Chrome with
`PLAYWRIGHT_CHROMIUM='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'`.

## Local bridge

`src/engine.ts` calls the Tauri commands. Rust keeps the folders chosen in
the native picker and starts `bridge/worker.py` with a JSON request.
The bridge returns its results as JSONL v1 and calls the QCE Python entry
points. Agent events carry the tool type, the decision and the duration.
Arguments, file contents and answers are not included in the audit.
Stopping an answer closes the process and its connection to LM Studio.
