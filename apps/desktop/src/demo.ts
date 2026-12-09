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
        content: "# Demo sample\nfrom .policy import Limits\n",
      },
      { path: "src/qce/policy.py", language: "python", content: policy },
      {
        path: "src/qce/tools.py",
        language: "python",
        content:
          '# Demo sample\nREAD_ONLY_TOOLS = ("list_directory", "read_file", "search_text", "git_inspect")\n',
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
          "# qce-workspace\n\nSample repository shipped with the QCE demo.\n",
      },
    ],
  },
  {
    id: "sandbox",
    label: "sandbox",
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
        content: "# Sandbox\n\nSmall TypeScript demo project.\n",
      },
    ],
  },
];

const sampleEvents: ToolEvent[] = [
  {
    id: "sample-1",
    tool: "list_directory",
    decision: "autorisé",
    subject: "Project root",
    detail: "6 files visible in the sample",
    durationMs: 12,
  },
  {
    id: "sample-2",
    tool: "read_file",
    decision: "autorisé",
    subject: "src/qce/policy.py",
    detail: "Reading the demo excerpt",
    durationMs: 8,
  },
  {
    id: "sample-3",
    tool: "read_file",
    decision: "refusé",
    subject: ".env",
    detail: "Sensitive file",
    durationMs: 2,
  },
];

const initialAnswer = [
  "The agent’s limits live in **`src/qce/policy.py`**. They cap how much code is read and the number of iterations per request.",
  "",
  "```python",
  policy.trimEnd(),
  "```",
  "",
  "The workspace is **read-only**. In this scenario, reading `.env` was denied because it is a sensitive file.",
].join("\n");

const conversations: Conversation[] = [
  {
    id: "inspection",
    workspaceId: "qce",
    title: "Workspace inspection",
    time: "10:42",
    messages: [
      {
        id: "initial-question",
        role: "user",
        text: "Where are the agent’s limits defined in this project?",
      },
      { id: "initial-answer", role: "assistant", text: initialAnswer },
    ],
    events: sampleEvents,
  },
  {
    id: "architecture",
    workspaceId: "qce",
    title: "Architecture landmarks",
    time: "Yesterday",
    messages: [
      {
        id: "architecture-question",
        role: "user",
        text: "What are the project’s entry points?",
      },
      {
        id: "architecture-answer",
        role: "assistant",
        text: "In this sample, **`src/qce/agent.py`** holds the agent’s entry point and **`src/qce/tools.py`** describes the read operations.",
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
        detail: `${workspace.files.length} files visible in the sample`,
      },
      { ...sampleEvents[1], id: `${runId}-read`, subject: path },
    ];
    for (const event of events) {
      await delay(270, signal);
      onEvent(event);
    }
    await delay(320, signal);
    return [
      "**Demo answer.** Here is an excerpt from the selected sample workspace.",
      "",
      `Excerpt from \`${path}\``,
      "",
      `\`\`\`${language ?? ""}`,
      content.trimEnd(),
      "```",
      "",
      "The events shown illustrate how a read works in QCE.",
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
