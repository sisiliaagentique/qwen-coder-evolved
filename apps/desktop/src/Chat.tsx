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
  "Give me an overview of this workspace",
  "Where are the agent’s limits defined?",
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
        aria-label="Message history"
      >
        <div className="chat-content">
          {messages.length === 0 ? (
            <div className="chat-empty">
              <span className="empty-icon">
                <MessageSquare size={24} />
              </span>
              <h2>A new conversation</h2>
              <p>
                {native
                  ? projectMode
                    ? "Ask the agent about the files in this folder."
                    : "Chat with the local model, or open a folder to use the agent."
                  : "Explore a sample workspace or try a starter question."}
              </p>
              <div className="starter-list">
                {(native && !projectMode
                  ? ["Explain what a unit test is"]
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
                    ? "Your message"
                    : `Message from ${productName}`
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
                        <span>Coding agent</span>
                      </div>
                      <SafeMarkdown text={message.text} />
                    </>
                  ) : (
                    <>
                      <span className="user-byline">You</span>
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
              aria-label="Answer in progress"
            >
              <img className="agent-avatar" src={logo} alt="" />
              <div className="message-body">
                <div className="message-byline">
                  <strong>{productName}</strong>
                  <span>Answer in progress</span>
                </div>
                <p className="stream-text">{partial}</p>
              </div>
            </article>
          )}
          {pending && (
            <div className="chat-notice" role="status">
              <span className="progress-dot" />{" "}
              {native
                ? "Local answer in progress…"
                : "Simulated answer in progress…"}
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
            aria-label={`Message to ${productName}`}
            placeholder={`Write a message to ${productName}…`}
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
                  aria-label="Agent mode"
                >
                  <button
                    type="button"
                    className={agentMode === "read" ? "mode-active" : ""}
                    aria-pressed={agentMode === "read"}
                    disabled={pending}
                    onClick={() => onModeChange("read")}
                  >
                    <LockKeyhole size={13} /> Read-only
                  </button>
                  <button
                    type="button"
                    className={agentMode === "edit" ? "mode-active" : ""}
                    aria-pressed={agentMode === "edit"}
                    disabled={pending}
                    title="Every write is shown as a diff and applied only if you approve it"
                    onClick={() => onModeChange("edit")}
                  >
                    <PencilLine size={13} /> Approved edits
                  </button>
                  {agentMode === "edit" && (
                    <label
                      className="mode-commands"
                      title="Sandboxed commands; risky commands need your approval"
                    >
                      <input
                        type="checkbox"
                        checked={allowCommands}
                        disabled={pending}
                        onChange={(event) =>
                          onCommandsChange(event.target.checked)
                        }
                      />
                      <Terminal size={13} /> Commands
                    </label>
                  )}
                </span>
              ) : (
                <span className="read-only">
                  <LockKeyhole size={13} />{" "}
                  {native && !projectMode ? "Simple chat" : "Read-only"}
                </span>
              )}
            </div>
            {pending ? (
              <button
                className="send-button"
                type="button"
                onClick={onCancel}
                title={native ? "Stop the answer" : "Stop the simulation"}
                aria-label={native ? "Stop the answer" : "Stop the simulation"}
              >
                <Square size={14} fill="currentColor" />
              </button>
            ) : (
              <button
                className="send-button"
                type="submit"
                disabled={!canSend}
                title="Send (Enter)"
                aria-label="Send message"
              >
                <ArrowUp size={19} />
              </button>
            )}
          </div>
        </form>
        <p className="composer-note">
          {native
            ? projectMode
              ? "The agent handles each request separately."
              : "The conversation stays in this session."
            : "Answers and actions are simulated."}{" "}
          <span>Shift + Enter for a new line</span>
        </p>
      </div>
    </section>
  );
}
