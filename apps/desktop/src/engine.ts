import { Channel, invoke, isTauri } from "@tauri-apps/api/core";
import type { Message, ToolEvent } from "./types";

export const isNative = isTauri();

export interface ModelStatus {
  model: string;
  profile: string;
  loaded: boolean;
  context: number | null;
}

interface DirectoryEntry {
  name: string;
  path: string;
  folder: boolean;
}

interface Directory {
  entries: DirectoryEntry[];
  truncated: boolean;
}

interface FilePage {
  text: string;
  nextLine: number | null;
}

export interface BenchmarkRun {
  source: string;
  label: string;
  profile: string | null;
  total: number;
  passed: number;
  errors: number;
  truncated: number;
  latency: number | null;
}

type NativeEvent =
  | { kind: "started" }
  | { kind: "delta"; text: string }
  | { kind: "tool"; event: ToolEvent };

export function errorText(error: unknown, fallback: string) {
  return typeof error === "string" && error ? error : fallback;
}

function request<T>(
  operation: { op: string } & Record<string, unknown>,
  workspaceId?: string,
) {
  return invoke<T>("qce_request", { operation, workspaceId });
}

export const engine = {
  pickWorkspace: () =>
    invoke<{ id: string; label: string } | null>("qce_pick_workspace"),
  status: () => request<ModelStatus>({ op: "status" }),
  reports: () => request<BenchmarkRun[]>({ op: "reports" }),
  list: (id: string, path: string) =>
    request<Directory>({ op: "list", path }, id),
  read: (id: string, path: string, line: number) =>
    request<FilePage>({ op: "read", path, line }, id),
  search: (id: string, query: string) =>
    request<string>({ op: "search", query }, id),
  git: (id: string) => request<string>({ op: "git" }, id),

  async run(
    workspaceId: string | undefined,
    messages: Message[],
    signal: AbortSignal,
    onEvent: (event: ToolEvent) => void,
    onDelta: (delta: string) => void,
  ) {
    const runId = crypto.randomUUID();
    const cancel = () => {
      void invoke("qce_cancel", { runId }).catch(() => undefined);
    };
    const events = new Channel<NativeEvent>();
    events.onmessage = (message) => {
      if (signal.aborted) {
        if (message.kind === "started") cancel();
        return;
      }
      if (message.kind === "tool") onEvent(message.event);
      if (message.kind === "delta") onDelta(message.text);
    };
    const operation = workspaceId
      ? { op: "agent", question: messages.at(-1)?.text }
      : {
          op: "chat",
          messages: messages.slice(-24).map(({ role, text }) => ({
            role,
            content: text.slice(0, 16000),
          })),
        };
    signal.throwIfAborted();
    signal.addEventListener("abort", cancel, { once: true });
    try {
      return await invoke<{ answer: string; stop: string | null }>(
        "qce_generate",
        {
          operation,
          workspaceId,
          runId,
          events,
        },
      );
    } finally {
      signal.removeEventListener("abort", cancel);
    }
  },
};
