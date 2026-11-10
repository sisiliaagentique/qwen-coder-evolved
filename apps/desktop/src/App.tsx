import {
  Activity,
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
import logo from "../../../docs/assets/logo.png";
import { Chat } from "./Chat";
import { demo } from "./demo";
import { Inspector } from "./Inspector";
import type { Conversation } from "./types";
import { Audit, Settings } from "./Views";

type Page = "chat" | "audit" | "settings";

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
  const [conversations, setConversations] = useState(demo.conversations);
  const [activeId, setActiveId] = useState(demo.conversations[0].id);
  const [page, setPage] = useState<Page>("chat");
  const [sidebarPreference, setSidebarPreference] = useState<boolean>();
  const [contextPreference, setContextPreference] = useState<boolean>();
  const [unavailable, setUnavailable] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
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
    conversations.find((item) => item.id === activeId) ?? demo.conversations[0];
  const workspace =
    demo.workspaces.find((item) => item.id === active.workspaceId) ??
    demo.workspaces[0];
  const workConversations = conversations.filter(
    (item) => item.workspaceId === workspace.id,
  );

  const stop = useCallback(() => {
    activeRun.current?.abort();
    activeRun.current = null;
    setPending(false);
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
      const reply = await demo.run(workspace, controller.signal, (event) => {
        update((item) => ({ ...item, events: [...item.events, event] }));
      });
      const answer = {
        id: crypto.randomUUID(),
        role: "assistant" as const,
        text: reply,
      };
      update((item) => ({ ...item, messages: [...item.messages, answer] }));
    } catch {
      if (!controller.signal.aborted)
        setError("La simulation a échoué. Tu peux envoyer un nouveau message.");
    } finally {
      if (activeRun.current === controller) {
        activeRun.current = null;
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
            <span className="brand-mark">
              <img src={logo} alt="" />
            </span>
            <div>
              <strong>QCE</strong>
              <span>Qwen Coder Evolved</span>
            </div>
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
              {demo.workspaces.map((item) => (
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
                <small>Données de démonstration</small>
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
                : "Paramètres"}
          </strong>
        </div>
        <div className="topbar-actions">
          <span className="demo-badge">
            <FlaskConical size={14} /> Mode démo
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
                  <GitBranch size={14} />
                  <span>{workspace.branch}</span>
                  <span className="meta-separator" />
                  <span>Projet fictif</span>
                </div>
              </div>
              <span
                className={`connection-label ${unavailable ? "connection-error" : ""}`}
              >
                <span
                  className={`status-dot ${unavailable ? "dot-error" : "dot-simulated"}`}
                />
                {unavailable ? "Modèle indisponible · démo" : "Modèle simulé"}
              </span>
            </header>
            <Chat
              key={active.id}
              messages={active.messages}
              pending={pending}
              error={error}
              model={demo.model}
              unavailable={unavailable}
              onSend={(text) => {
                void send(text);
              }}
              onCancel={stop}
            />
          </>
        )}
        {page === "audit" && <Audit conversations={conversations} />}
        {page === "settings" && (
          <Settings
            model={demo.model}
            unavailable={unavailable}
            onSetUnavailable={setUnavailable}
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
