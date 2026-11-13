import {
  ArrowUp,
  LockKeyhole,
  MessageSquare,
  PencilLine,
  Square,
  Terminal,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { logo, productName } from "./branding";
import { SafeMarkdown } from "./SafeMarkdown";
import type { AgentMode, Message } from "./types";

const starters = [
  "Présente-moi ce workspace",
  "Où sont définies les limites de l’agent ?",
];

interface ChatProps {
  messages: Message[];
  pending: boolean;
  error: string | null;
  model: string;
  unavailable: boolean;
  native: boolean;
  projectMode: boolean;
  partial: string;
  agentMode: AgentMode;
  allowCommands: boolean;
  onModeChange: (mode: AgentMode) => void;
  onCommandsChange: (allowed: boolean) => void;
  onSend: (text: string) => void;
  onCancel: () => void;
}

export function Chat({
  messages,
  pending,
  error,
  model,
  unavailable,
  native,
  projectMode,
  partial,
  agentMode,
  allowCommands,
  onModeChange,
  onCommandsChange,
  onSend,
  onCancel,
}: ChatProps) {
  const [draft, setDraft] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const previousCount = useRef(messages.length);
  const canSend = Boolean(draft.trim()) && !pending;

  useEffect(() => {
    if (messages.length !== previousCount.current || pending || error) {
      const element = list.current;
      if (element) element.scrollTop = element.scrollHeight;
    }
    previousCount.current = messages.length;
  }, [messages.length, pending, error, partial]);

  function send(text: string) {
    const message = text.trim();
    if (!message || pending) return;
    onSend(message);
    setDraft("");
    input.current?.focus();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    send(draft);
  }

  return (
    <section className="chat" aria-label="Conversation">
      <div
        className="chat-scroll"
        ref={list}
        tabIndex={0}
        role="region"
        aria-label="Historique des messages"
      >
        <div className="chat-content">
          {messages.length === 0 ? (
            <div className="chat-empty">
              <span className="empty-icon">
                <MessageSquare size={24} />
              </span>
              <h2>Une nouvelle conversation</h2>
              <p>
                {native
                  ? projectMode
                    ? "Interroge l’agent sur les fichiers de ce dossier."
                    : "Discute avec le modèle local ou ouvre un dossier pour utiliser l’agent."
                  : "Explore un workspace fictif ou essaie une question de départ."}
              </p>
              <div className="starter-list">
                {(native && !projectMode
                  ? ["Explique le principe d’un test unitaire"]
                  : starters
                ).map((text) => (
                  <button
                    className="secondary-button"
                    key={text}
                    onClick={() => send(text)}
                  >
                    {text}
                    <ArrowUp size={14} />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((message) => (
              <article
                key={message.id}
                className={`message message-${message.role}`}
                aria-label={
                  message.role === "user"
                    ? "Message de toi"
                    : `Message de ${productName}`
                }
              >
                {message.role === "assistant" && (
                  <img className="agent-avatar" src={logo} alt="" />
                )}
                <div className="message-body">
                  {message.role === "assistant" ? (
                    <>
                      <div className="message-byline">
                        <strong>{productName}</strong>
                        <span>Agent de code</span>
                      </div>
                      <SafeMarkdown text={message.text} />
                    </>
                  ) : (
                    <>
                      <span className="user-byline">Toi</span>
                      <p>{message.text}</p>
                    </>
                  )}
                </div>
              </article>
            ))
          )}
          {partial && (
            <article
              className="message message-assistant"
              aria-label="Réponse en cours"
            >
              <img className="agent-avatar" src={logo} alt="" />
              <div className="message-body">
                <div className="message-byline">
                  <strong>{productName}</strong>
                  <span>Réponse en cours</span>
                </div>
                <p className="stream-text">{partial}</p>
              </div>
            </article>
          )}
          {pending && (
            <div className="chat-notice" role="status">
              <span className="progress-dot" />{" "}
              {native
                ? "Réponse locale en cours…"
                : "Réponse simulée en cours…"}
            </div>
          )}
          {error && (
            <div className="chat-notice chat-error" role="alert">
              {error}
            </div>
          )}
        </div>
      </div>

      <div className="composer-area">
        <form className="composer" onSubmit={submit}>
          <textarea
            ref={input}
            aria-label={`Message à ${productName}`}
            placeholder={`Écris un message à ${productName}…`}
            rows={2}
            value={draft}
            maxLength={12000}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault();
                send(draft);
              }
            }}
          />
          <div className="composer-actions">
            <div className="composer-metadata">
              <span className="model-chip">
                <span
                  className={`status-dot ${unavailable ? "dot-error" : native ? "local-ready" : "dot-simulated"}`}
                />
                {model}
              </span>
              {native && projectMode ? (
                <span
                  className="mode-switch"
                  role="group"
                  aria-label="Mode de l’agent"
                >
                  <button
                    type="button"
                    className={agentMode === "read" ? "mode-active" : ""}
                    aria-pressed={agentMode === "read"}
                    disabled={pending}
                    onClick={() => onModeChange("read")}
                  >
                    <LockKeyhole size={13} /> Lecture seule
                  </button>
                  <button
                    type="button"
                    className={agentMode === "edit" ? "mode-active" : ""}
                    aria-pressed={agentMode === "edit"}
                    disabled={pending}
                    title="Chaque écriture est montrée en diff et appliquée seulement si tu la valides"
                    onClick={() => onModeChange("edit")}
                  >
                    <PencilLine size={13} /> Édition validée
                  </button>
                  {agentMode === "edit" && (
                    <label
                      className="mode-commands"
                      title="Commandes en bac à sable ; les commandes risquées demandent ta validation"
                    >
                      <input
                        type="checkbox"
                        checked={allowCommands}
                        disabled={pending}
                        onChange={(event) =>
                          onCommandsChange(event.target.checked)
                        }
                      />
                      <Terminal size={13} /> Commandes
                    </label>
                  )}
                </span>
              ) : (
                <span className="read-only">
                  <LockKeyhole size={13} />{" "}
                  {native && !projectMode ? "Chat simple" : "Lecture seule"}
                </span>
              )}
            </div>
            {pending ? (
              <button
                className="send-button"
                type="button"
                onClick={onCancel}
                title={native ? "Arrêter la réponse" : "Arrêter la simulation"}
                aria-label={
                  native ? "Arrêter la réponse" : "Arrêter la simulation"
                }
              >
                <Square size={14} fill="currentColor" />
              </button>
            ) : (
              <button
                className="send-button"
                type="submit"
                disabled={!canSend}
                title="Envoyer (Entrée)"
                aria-label="Envoyer le message"
              >
                <ArrowUp size={19} />
              </button>
            )}
          </div>
        </form>
        <p className="composer-note">
          {native
            ? projectMode
              ? "L’agent traite chaque demande séparément."
              : "La conversation reste dans cette session."
            : "Les réponses et les actions sont simulées."}{" "}
          <span>Maj + Entrée pour un saut de ligne</span>
        </p>
      </div>
    </section>
  );
}
