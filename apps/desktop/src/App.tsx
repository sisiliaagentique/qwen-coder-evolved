import {
  Activity,
  ChartNoAxesColumnIncreasing,
  ChevronDown,
  ChevronRight,
  FlaskConical,
  Folder,
  GitBranch,
  LayoutPanelLeft,
  MessageSquare,
  PanelRight,
  Plus,
  Settings2,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { logo, productName } from "./branding";
import { ApprovalPanel } from "./Approval";
import { Chat } from "./Chat";
import { demo } from "./demo";
import { engine, errorText, isNative, type ModelStatus } from "./engine";
import { Inspector } from "./Inspector";
import type {
  AgentMode,
  ApprovalRequest,
  Conversation,
  ToolEvent,
  Workspace,
} from "./types";
import { Audit, Benchmarks, Settings } from "./Views";

type Page = "chat" | "audit" | "settings" | "reports";

const CHAT_WORKSPACE: Workspace = {
  id: "chat",
  label: "Chat simple",
  branch: "",
  files: [],
};

const timestamp = new Intl.DateTimeFormat("fr-FR", {
  hour: "2-digit",
  minute: "2-digit",
});

function useSmallWindow(query: string) {
  const subscribe = useCallback(
    (notify: () => void) => {
      const media = window.matchMedia(query);
      media.addEventListener("change", notify);
      return () => media.removeEventListener("change", notify);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(query).matches,
  );
}

function freshConversation(workspaceId: string): Conversation {
  return {
    id: crypto.randomUUID(),
    workspaceId,
    title: "Nouvelle conversation",
    time: timestamp.format(new Date()),
    messages: [],
    events: [],
  };
}

export default function App() {
  const [conversations, setConversations] = useState(() =>
    isNative ? [freshConversation(CHAT_WORKSPACE.id)] : demo.conversations,
  );
  const [activeId, setActiveId] = useState(conversations[0].id);
  const [workspaces, setWorkspaces] = useState(
    isNative ? [CHAT_WORKSPACE] : demo.workspaces,
  );
  const [status, setStatus] = useState<ModelStatus>();
  const [statusError, setStatusError] = useState("");
  const [checking, setChecking] = useState(isNative);
  const [partial, setPartial] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");
  const pickingWorkspace = useRef(false);
  const [page, setPage] = useState<Page>("chat");
  const [sidebarPreference, setSidebarPreference] = useState<boolean>();
  const [contextPreference, setContextPreference] = useState<boolean>();
  const [unavailable, setUnavailable] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Mode de l'agent sur un dossier : lecture seule par défaut ; édition = chaque écriture validée par toi.
  const [agentMode, setAgentMode] = useState<AgentMode>("read");
  const [allowCommands, setAllowCommands] = useState(false);
  const [approval, setApproval] = useState<{
    request: ApprovalRequest;
    decide: (approve: boolean, comment: string) => Promise<void>;
  } | null>(null);
  const activeRun = useRef<AbortController>(null);
  const sidebar = useRef<HTMLElement>(null);
  const context = useRef<HTMLElement>(null);
  const narrowContext = useSmallWindow("(max-width: 1080px)");
  const narrowSidebar = useSmallWindow("(max-width: 740px)");
  const sidebarOpen = sidebarPreference ?? !narrowSidebar;
  const contextOpen = contextPreference ?? !narrowContext;
  const sidebarOverlay = sidebarOpen && narrowSidebar;
  const contextOverlay =
    page === "chat" && contextOpen && narrowContext && !sidebarOverlay;

  const active =
    conversations.find((item) => item.id === activeId) ?? conversations[0];
  const workspace =
    workspaces.find((item) => item.id === active.workspaceId) ?? workspaces[0];
  const projectMode = isNative && workspace.id !== CHAT_WORKSPACE.id;
  const modelLabel = isNative && !status ? "LM Studio" : demo.model;
  const workConversations = conversations.filter(
    (item) => item.workspaceId === workspace.id,
  );

  const stop = useCallback(() => {
    activeRun.current?.abort();
    setApproval(null); // processus arrêté : la demande en attente ne sera jamais appliquée
    setPartial("");
    if (!isNative) {
      activeRun.current = null;
      setPending(false);
    }
  }, []);

  const switchConversation = useCallback(
    (id: string) => {
      if (id !== activeId) {
        stop();
        setError(null);
        setActiveId(id);
      }
      setPage("chat");
      if (narrowSidebar) setSidebarPreference(false);
    },
    [activeId, narrowSidebar, stop],
  );

  const createConversation = useCallback(
    (workspaceId: string) => {
      const conversation = freshConversation(workspaceId);
      setConversations((items) => [conversation, ...items]);
      switchConversation(conversation.id);
    },
    [switchConversation],
  );

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        createConversation(workspace.id);
      }
      if (event.key === "Escape") {
        if (narrowSidebar) setSidebarPreference(false);
        if (narrowContext) setContextPreference(false);
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [createConversation, narrowContext, narrowSidebar, workspace.id]);

  useEffect(() => {
    const panel = sidebarOverlay
      ? sidebar.current
      : contextOverlay
        ? context.current
        : null;
    if (!panel) return;
    const previous = document.activeElement;
    panel.querySelector("button")?.focus();
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus();
    };
  }, [sidebarOverlay, contextOverlay]);

  const refreshStatus = useCallback(async () => {
    setChecking(true);
    setStatusError("");
    try {
      setStatus(await engine.status());
    } catch (problem) {
      setStatus(undefined);
      setStatusError(errorText(problem, "LM Studio est indisponible."));
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (isNative) void refreshStatus();
  }, [refreshStatus]);

  async function pickWorkspace() {
    if (pickingWorkspace.current) return;
    pickingWorkspace.current = true;
    setWorkspaceError("");
    try {
      const picked = await engine.pickWorkspace();
      if (!picked) return;
      setWorkspaces((items) =>
        items.some((item) => item.id === picked.id)
          ? items
          : [...items, { ...picked, branch: "", files: [] }],
      );
      changeWorkspace(picked.id);
    } catch (problem) {
      setWorkspaceError(errorText(problem, "Impossible d’ouvrir le dossier."));
    } finally {
      pickingWorkspace.current = false;
    }
  }

  function changeWorkspace(id: string) {
    const existing = conversations.find((item) => item.workspaceId === id);
    if (existing) switchConversation(existing.id);
    else createConversation(id);
  }

  function navigate(next: Page) {
    setPage(next);
    if (narrowSidebar) setSidebarPreference(false);
  }

  async function send(text: string) {
    if (activeRun.current) return;
    const id = active.id;
    const message = { id: crypto.randomUUID(), role: "user" as const, text };
    function update(change: (item: Conversation) => Conversation) {
      setConversations((items) =>
        items.map((item) => (item.id === id ? change(item) : item)),
      );
    }
    update((item) => ({
      ...item,
      title: item.messages.length ? item.title : text.slice(0, 48),
      messages: [...item.messages, message],
    }));
    setError(null);
    setPartial("");
    if (unavailable) {
      setError(
        "Modèle indisponible dans ce scénario. Tu peux changer le scénario dans Paramètres.",
      );
      return;
    }
    const controller = new AbortController();
    activeRun.current = controller;
    setPending(true);
    try {
      const onEvent = (event: ToolEvent) => {
        if (!controller.signal.aborted) {
          update((item) => ({ ...item, events: [...item.events, event] }));
        }
      };
      let reply: string;
      if (isNative) {
        const result = await engine.run(
          projectMode ? workspace.id : undefined,
          [...active.messages, message],
          controller.signal,
          onEvent,
          (delta) => setPartial((current) => current + delta),
          projectMode
            ? {
                mode: agentMode,
                commands: allowCommands,
                onApproval: (request, decide) =>
                  setApproval({ request, decide }),
              }
            : undefined,
        );
        reply = result.answer;
        if (result.mode === "edit" && result.changes?.length) {
          reply +=
            `\n\n_${result.changes.length} changement(s) appliqué(s) après ta validation : ` +
            result.changes.map((change) => `\`${change.path}\``).join(", ") +
            `. Annulables (session \`${result.session}\`)._`;
        }
        if (projectMode && result.stop && result.stop !== "réponse") {
          reply +=
            "\n\n_L’agent a atteint sa limite d’exécution ou rencontré des erreurs répétées._";
        }
        if (!status && !controller.signal.aborted) void refreshStatus();
      } else {
        reply = await demo.run(workspace, controller.signal, onEvent);
      }
      if (controller.signal.aborted) return;
      if (!reply.trim()) throw "Le modèle a renvoyé une réponse vide.";
      const answer = {
        id: crypto.randomUUID(),
        role: "assistant" as const,
        text: reply,
      };
      update((item) => ({ ...item, messages: [...item.messages, answer] }));
    } catch (problem) {
      if (!controller.signal.aborted) {
        setError(
          errorText(
            problem,
            isNative
              ? "La requête locale a échoué. Tu peux réessayer."
              : "La simulation a échoué. Tu peux envoyer un nouveau message.",
          ),
        );
        if (isNative) void refreshStatus();
      }
    } finally {
      if (activeRun.current === controller) {
        activeRun.current = null;
        setApproval(null);
        setPartial("");
        setPending(false);
      }
    }
  }

  return (
    <div
      className={`shell ${sidebarOpen ? "has-sidebar" : ""} ${page === "chat" && contextOpen ? "has-context" : ""}`}
    >
      {sidebarOpen && (
        <aside
          className="sidebar"
          id="navigation"
          aria-label="Navigation principale"
          ref={sidebar}
          inert={contextOverlay}
        >
          <div className="brand">
            <img className="brand-mark" src={logo} alt="" />
            <strong>{productName}</strong>
            <button
              className="icon-button mobile-close"
              type="button"
              onClick={() => setSidebarPreference(false)}
              aria-label="Fermer la navigation"
              title="Fermer la navigation"
            >
              <X size={17} />
            </button>
          </div>
          <div className="sidebar-body">
            <button
              type="button"
              className="new-chat"
              onClick={() => createConversation(workspace.id)}
            >
              <Plus size={17} />
              <span>Nouvelle conversation</span>
              <kbd aria-hidden="true">⌘ K</kbd>
            </button>
            <nav aria-label="Espaces de travail" className="sidebar-group">
              <h2>
                Espaces de travail <ChevronDown size={13} />
              </h2>
              {workspaces.map((item) => (
                <button
                  className={`sidebar-item workspace-item ${item.id === workspace.id ? "selected-workspace" : ""}`}
                  type="button"
                  key={item.id}
                  aria-pressed={item.id === workspace.id}
                  onClick={() => changeWorkspace(item.id)}
                >
                  <Folder size={16} />
                  <span>{item.label}</span>
                  {item.id === workspace.id && (
                    <span className="workspace-dot" />
                  )}
                </button>
              ))}
              {isNative && (
                <button
                  className="sidebar-item workspace-open"
                  type="button"
                  onClick={() => {
                    void pickWorkspace();
                  }}
                >
                  <Plus size={16} />
                  <span>Ouvrir un dossier…</span>
                </button>
              )}
              {workspaceError && (
                <p className="panel-empty" role="alert">
                  {workspaceError}
                </p>
              )}
            </nav>
            <nav aria-label="Conversations" className="sidebar-group">
              <h2>
                Conversations <span>{workConversations.length}</span>
              </h2>
              {workConversations.map((item) => (
                <button
                  className={`sidebar-item conversation-item ${item.id === activeId && page === "chat" ? "selected-conversation" : ""}`}
                  type="button"
                  key={item.id}
                  aria-current={
                    item.id === activeId && page === "chat" ? "page" : undefined
                  }
                  onClick={() => switchConversation(item.id)}
                  title={item.title}
                >
                  <MessageSquare size={15} />
                  <span>{item.title}</span>
                  <small>{item.time}</small>
                </button>
              ))}
            </nav>
          </div>
          <div className="sidebar-footer">
            <nav aria-label="Application">
              <button
                className={`sidebar-item ${page === "audit" ? "current-page" : ""}`}
                type="button"
                onClick={() => navigate("audit")}
                aria-current={page === "audit" ? "page" : undefined}
              >
                <Activity size={16} />
                <span>Journal d’audit</span>
              </button>
              {isNative && (
                <button
                  className={`sidebar-item ${page === "reports" ? "current-page" : ""}`}
                  type="button"
                  aria-current={page === "reports" ? "page" : undefined}
                  onClick={() => navigate("reports")}
                >
                  <ChartNoAxesColumnIncreasing size={16} />
                  <span>Benchmarks</span>
                </button>
              )}
              <button
                className={`sidebar-item ${page === "settings" ? "current-page" : ""}`}
                type="button"
                onClick={() => navigate("settings")}
                aria-current={page === "settings" ? "page" : undefined}
              >
                <Settings2 size={16} />
                <span>Paramètres</span>
              </button>
            </nav>
            <div className="local-status">
              <span className="local-mark">
                <ShieldCheck size={16} />
              </span>
              <div>
                <strong>Mode local</strong>
                <small>
                  {isNative ? "Lecture seule" : "Données de démonstration"}
                </small>
              </div>
            </div>
          </div>
        </aside>
      )}
      {sidebarOverlay && (
        <button
          type="button"
          className="overlay sidebar-overlay"
          tabIndex={-1}
          aria-label="Masquer la navigation"
          onClick={() => setSidebarPreference(false)}
        />
      )}

      <header className="topbar" inert={sidebarOverlay}>
        <button
          type="button"
          className="icon-button sidebar-toggle"
          aria-label="Afficher ou masquer la navigation"
          title="Afficher ou masquer la navigation"
          aria-expanded={sidebarOpen}
          onClick={() => setSidebarPreference(!sidebarOpen)}
        >
          <LayoutPanelLeft size={17} />
        </button>
        <div className="breadcrumbs">
          <Folder size={15} />
          <span>{workspace.label}</span>
          <ChevronRight size={13} />
          <strong>
            {page === "chat"
              ? "Agent"
              : page === "audit"
                ? "Audit"
                : page === "reports"
                  ? "Benchmarks"
                  : "Paramètres"}
          </strong>
        </div>
        <div className="topbar-actions">
          <span className="demo-badge">
            {isNative ? (
              <>
                <ShieldCheck size={14} /> Local
              </>
            ) : (
              <>
                <FlaskConical size={14} /> Mode démo
              </>
            )}
          </span>
          {page === "chat" && (
            <button
              type="button"
              className={`icon-button context-toggle ${contextOpen ? "toggle-active" : ""}`}
              aria-label="Afficher ou masquer le contexte"
              title="Afficher ou masquer le contexte"
              aria-expanded={contextOpen}
              onClick={() => setContextPreference(!contextOpen)}
            >
              <PanelRight size={18} />
            </button>
          )}
        </div>
      </header>
      <main className="main" inert={sidebarOverlay || contextOverlay}>
        {page === "chat" && (
          <>
            <header className="workspace-header">
              <div className="workspace-title">
                <span className="eyebrow">
                  <span className="eyebrow-mark" /> Espace agent
                </span>
                <h1>{active.title}</h1>
                <div className="workspace-meta">
                  {isNative ? (
                    <>
                      <ShieldCheck size={14} />
                      <span>
                        {projectMode
                          ? agentMode === "edit"
                            ? "Agent · édition validée"
                            : "Agent · lecture seule"
                          : "Chat simple"}
                      </span>
                    </>
                  ) : (
                    <>
                      <GitBranch size={14} />
                      <span>{workspace.branch}</span>
                      <span className="meta-separator" />
                      <span>Projet fictif</span>
                    </>
                  )}
                </div>
              </div>
              <span
                className={`connection-label ${(isNative ? statusError : unavailable) ? "connection-error" : ""}`}
              >
                <span
                  className={`status-dot ${isNative && status ? "local-ready" : (isNative ? statusError : unavailable) ? "dot-error" : "dot-simulated"}`}
                />
                {isNative
                  ? checking
                    ? "Vérification…"
                    : status?.loaded
                      ? "LM Studio connecté"
                      : status
                        ? "Modèle disponible"
                        : "LM Studio indisponible"
                  : unavailable
                    ? "Modèle indisponible · démo"
                    : "Modèle simulé"}
              </span>
            </header>
            {approval && (
              <ApprovalPanel
                key={approval.request.id}
                request={approval.request}
                onDecide={(approve, comment) => {
                  const { decide } = approval;
                  setApproval(null);
                  void decide(approve, comment).catch(() =>
                    setError(
                      "La décision n’a pas pu être transmise au moteur.",
                    ),
                  );
                }}
              />
            )}
            <Chat
              key={active.id}
              agentMode={agentMode}
              allowCommands={allowCommands}
              onModeChange={setAgentMode}
              onCommandsChange={setAllowCommands}
              messages={active.messages}
              pending={pending}
              error={error}
              model={modelLabel}
              unavailable={isNative ? Boolean(statusError) : unavailable}
              native={isNative}
              projectMode={projectMode}
              partial={partial}
              onSend={(text) => {
                void send(text);
              }}
              onCancel={stop}
            />
          </>
        )}
        {page === "audit" && (
          <Audit conversations={conversations} native={isNative} />
        )}
        {page === "reports" && <Benchmarks />}
        {page === "settings" && (
          <Settings
            model={demo.model}
            unavailable={unavailable}
            onSetUnavailable={setUnavailable}
            native={isNative}
            status={status}
            statusError={statusError}
            checking={checking}
            onRefresh={() => {
              void refreshStatus();
            }}
          />
        )}
      </main>
      {page === "chat" && contextOpen && (
        <>
          {contextOverlay && (
            <button
              type="button"
              className="overlay context-overlay"
              tabIndex={-1}
              aria-label="Masquer le contexte"
              onClick={() => setContextPreference(false)}
            />
          )}
          <Inspector
            key={workspace.id}
            panelRef={context}
            native={isNative}
            inert={sidebarOverlay}
            workspace={workspace}
            events={active.events}
            onClose={() => setContextPreference(false)}
          />
        </>
      )}
    </div>
  );
}
