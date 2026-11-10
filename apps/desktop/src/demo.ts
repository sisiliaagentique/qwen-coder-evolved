import type { Conversation, ToolEvent, Workspace } from "./types";

const policy = [
  "class Limits:",
  "    max_read_lines = 80",
  "    max_search_results = 40",
  "    max_iterations = 8",
  "",
].join("\n");

const workspaces: Workspace[] = [
  {
    id: "qce",
    label: "qce-workspace",
    branch: "main",
    files: [
      {
        path: "src/qce/agent.py",
        language: "python",
        content: "# Exemple de démonstration\nfrom .policy import Limits\n",
      },
      { path: "src/qce/policy.py", language: "python", content: policy },
      {
        path: "src/qce/tools.py",
        language: "python",
        content:
          '# Exemple de démonstration\nREAD_ONLY_TOOLS = ("list_directory", "read_file", "search_text", "git_inspect")\n',
      },
      {
        path: "tests/test_policy.py",
        language: "python",
        content:
          "from qce.policy import Limits\n\nassert Limits.max_iterations == 8\n",
      },
      {
        path: "config.toml",
        language: "toml",
        content: '[agent]\nmode = "read-only"\n',
      },
      {
        path: "README.md",
        language: "markdown",
        content:
          "# qce-workspace\n\nDépôt fictif fourni avec la démonstration QCE.\n",
      },
    ],
  },
  {
    id: "sandbox",
    label: "bac-a-sable",
    branch: "main",
    files: [
      {
        path: "src/format.ts",
        language: "typescript",
        content:
          "export function format(value: string) {\n  return value.trim();\n}\n",
      },
      {
        path: "README.md",
        language: "markdown",
        content: "# Bac à sable\n\nPetit projet TypeScript de démonstration.\n",
      },
    ],
  },
];

const sampleEvents: ToolEvent[] = [
  {
    id: "sample-1",
    tool: "list_directory",
    decision: "autorisé",
    subject: "Racine du projet",
    detail: "6 fichiers visibles dans l’exemple",
    durationMs: 12,
  },
  {
    id: "sample-2",
    tool: "read_file",
    decision: "autorisé",
    subject: "src/qce/policy.py",
    detail: "Lecture de l’extrait de démonstration",
    durationMs: 8,
  },
  {
    id: "sample-3",
    tool: "read_file",
    decision: "refusé",
    subject: ".env",
    detail: "Fichier sensible",
    durationMs: 2,
  },
];

const initialAnswer = [
  "Les limites de l’agent sont regroupées dans **`src/qce/policy.py`**. Elles bornent la quantité de code lue et le nombre d’itérations par demande.",
  "",
  "```python",
  policy.trimEnd(),
  "```",
  "",
  "Le workspace est en **lecture seule**. Dans ce scénario, la lecture de `.env` a été refusée car il s’agit d’un fichier sensible.",
].join("\n");

const conversations: Conversation[] = [
  {
    id: "inspection",
    workspaceId: "qce",
    title: "Inspection du workspace",
    time: "10:42",
    messages: [
      {
        id: "initial-question",
        role: "user",
        text: "Où sont définies les limites de l’agent dans ce projet ?",
      },
      { id: "initial-answer", role: "assistant", text: initialAnswer },
    ],
    events: sampleEvents,
  },
  {
    id: "architecture",
    workspaceId: "qce",
    title: "Repères d’architecture",
    time: "Hier",
    messages: [
      {
        id: "architecture-question",
        role: "user",
        text: "Quels sont les points d’entrée du projet ?",
      },
      {
        id: "architecture-answer",
        role: "assistant",
        text: "Dans cet exemple, **`src/qce/agent.py`** contient le point d’entrée de l’agent et **`src/qce/tools.py`** décrit les opérations de lecture.",
      },
    ],
    events: [],
  },
];

const model = "Qwen2.5-Coder 7B";

export const demo = {
  model,
  workspaces,
  conversations,
  async run(
    workspace: Workspace,
    signal: AbortSignal,
    onEvent: (event: ToolEvent) => void,
  ) {
    const { path, content, language } = workspace.files[0];
    const runId = crypto.randomUUID();
    const events: ToolEvent[] = [
      {
        ...sampleEvents[0],
        id: `${runId}-list`,
        detail: `${workspace.files.length} fichiers visibles dans l’exemple`,
      },
      { ...sampleEvents[1], id: `${runId}-read`, subject: path },
    ];
    for (const event of events) {
      await delay(270, signal);
      onEvent(event);
    }
    await delay(320, signal);
    return [
      "**Réponse de démonstration.** Voici un extrait de l’espace de travail fictif sélectionné.",
      "",
      `Extrait de \`${path}\``,
      "",
      `\`\`\`${language ?? ""}`,
      content.trimEnd(),
      "```",
      "",
      "Les événements affichés illustrent le déroulement d’une lecture dans QCE.",
    ].join("\n");
  },
};

function delay(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", stop);
      resolve();
    }, ms);
    function stop() {
      window.clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", stop, { once: true });
  });
}
