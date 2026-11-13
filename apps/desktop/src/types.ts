export type ToolDecision =
  "autorisé" | "refusé" | "invalide" | "erreur" | "répété";

export interface ToolEvent {
  id: string;
  tool: string;
  decision: ToolDecision;
  subject: string;
  detail: string;
  durationMs?: number;
}

export interface WorkspaceFile {
  path: string;
  content: string;
  language?: string;
}

export interface Workspace {
  id: string;
  label: string;
  branch: string;
  files: WorkspaceFile[];
}

export interface Message {
  id: string;
  role: "assistant" | "user";
  text: string;
}

export interface Conversation {
  id: string;
  workspaceId: string;
  title: string;
  time: string;
  messages: Message[];
  events: ToolEvent[];
}

export type AgentMode = "read" | "edit";

/** Demande de validation émise par le moteur (écriture avec diff, ou commande « à valider »). */
export interface ApprovalRequest {
  id: number;
  kind: "write" | "command";
  summary: string;
  path?: string;
  op?: string;
  diff?: string;
  notes?: string[];
  reason?: string;
  category?: string;
  network?: boolean;
  destructive?: boolean;
}
