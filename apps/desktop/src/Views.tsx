import { Activity, Database, LockKeyhole, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import {
  engine,
  errorText,
  type BenchmarkRun,
  type ModelStatus,
} from "./engine";
import { DecisionBadge, decisionLabels } from "./Inspector";
import type { Conversation, ToolDecision } from "./types";

const filters: Array<ToolDecision | "all"> = [
  "all",
  "autorisé",
  "refusé",
  "invalide",
  "erreur",
  "répété",
];

export function Audit({
  conversations,
  native,
}: {
  conversations: Conversation[];
  native: boolean;
}) {
  const [filter, setFilter] = useState<(typeof filters)[number]>("all");
  const events = conversations
    .flatMap((conversation) =>
      conversation.events.map((event) => ({
        ...event,
        conversation: conversation.title,
      })),
    )
    .filter((event) => filter === "all" || filter === event.decision);

  return (
    <section className="detail-view">
      <div className="detail-inner">
        <span className="eyebrow">
          <Activity size={14} /> Traceability
        </span>
        <h2>Audit log</h2>
        <p>
          {native
            ? "Decisions on the agent’s tool calls in this session’s conversations."
            : "Decisions and results of simulated tool calls, across all conversations."}
        </p>
        <div className="audit-controls">
          <label>
            Decision
            <select
              value={filter}
              onChange={(event) => {
                const value = filters.find(
                  (option) => option === event.target.value,
                );
                if (value) setFilter(value);
              }}
            >
              {filters.map((option) => (
                <option value={option} key={option}>
                  {option === "all" ? "All" : decisionLabels[option]}
                </option>
              ))}
            </select>
          </label>
          <span>
            {events.length} event{events.length === 1 ? "" : "s"}
          </span>
        </div>
        {events.length === 0 ? (
          <div className="settings-card panel-empty">
            No events for this filter.
          </div>
        ) : (
          <div className="audit-table" tabIndex={0} aria-label="Audit results">
            <table>
              <thead>
                <tr>
                  <th>Tool and target</th>
                  <th>Conversation</th>
                  <th>Decision</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id}>
                    <td>
                      <code>{event.tool}</code>
                      <small>
                        {event.subject} · {event.detail}
                      </small>
                    </td>
                    <td>{event.conversation}</td>
                    <td>
                      <DecisionBadge decision={event.decision} />
                    </td>
                    <td>
                      {event.durationMs === undefined
                        ? "—"
                        : `${event.durationMs} ms`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

export function Settings({
  model,
  unavailable,
  onSetUnavailable,
  native,
  status,
  statusError,
  checking,
  onRefresh,
}: {
  model: string;
  unavailable: boolean;
  onSetUnavailable: (unavailable: boolean) => void;
  native: boolean;
  status?: ModelStatus;
  statusError: string;
  checking: boolean;
  onRefresh: () => void;
}) {
  return (
    <section className="detail-view">
      <div className="detail-inner">
        <span className="eyebrow">
          <ShieldCheck size={15} /> Local app
        </span>
        <h2>Settings</h2>
        <p>
          {native
            ? "Connection to the local engine and model status."
            : "Demo configuration and scenarios."}
        </p>
        <section className="settings-card">
          <div className="settings-title">
            <Database size={17} />
            <h3>{native ? "Local model" : "Demo model"}</h3>
          </div>
          {native ? (
            <>
              <dl>
                <div>
                  <dt>Model</dt>
                  <dd>{status?.model ?? "—"}</dd>
                </div>
                <div>
                  <dt>Simple chat profile</dt>
                  <dd>{status?.profile ?? "—"}</dd>
                </div>
                <div>
                  <dt>Loaded context</dt>
                  <dd>
                    {status?.context
                      ? `${status.context.toLocaleString("en-US")} tokens`
                      : "—"}
                  </dd>
                </div>
                <div>
                  <dt>LM Studio connection</dt>
                  <dd>
                    {checking
                      ? "Checking…"
                      : status?.loaded
                        ? "Connected"
                        : status
                          ? "Model available, waiting to load"
                          : "Unavailable"}
                  </dd>
                </div>
              </dl>
              {statusError && (
                <p className="panel-empty" role="alert">
                  {statusError}
                </p>
              )}
              <button
                type="button"
                className="secondary-button"
                disabled={checking}
                onClick={onRefresh}
              >
                Check connection
              </button>
            </>
          ) : (
            <>
              <dl>
                <div>
                  <dt>Displayed model</dt>
                  <dd>{model}</dd>
                </div>
                <div>
                  <dt>Sample profile</dt>
                  <dd>
                    <code>code</code>
                  </dd>
                </div>
                <div>
                  <dt>LM Studio connection</dt>
                  <dd>Not available in this build</dd>
                </div>
              </dl>
              <label className="scenario-label">
                Demo scenario
                <select
                  value={unavailable ? "unavailable" : "normal"}
                  onChange={(event) =>
                    onSetUnavailable(event.target.value === "unavailable")
                  }
                >
                  <option value="normal">Simulated answers</option>
                  <option value="unavailable">Model unavailable</option>
                </select>
              </label>
            </>
          )}
        </section>
        <section className="settings-card">
          <div className="settings-title">
            <LockKeyhole size={17} />
            <h3>Permissions and integrations</h3>
          </div>
          <dl>
            <div>
              <dt>Displayed mode</dt>
              <dd>Read-only</dd>
            </div>
            <div>
              <dt>Diffs, writes and commands</dt>
              <dd>Planned</dd>
            </div>
            <div>
              <dt>
                {native
                  ? "Memory, RAG and MCP"
                  : "Benchmarks, memory, RAG and MCP"}
              </dt>
              <dd>Planned</dd>
            </div>
          </dl>
        </section>
      </div>
    </section>
  );
}

export function Benchmarks() {
  const [runs, setRuns] = useState<BenchmarkRun[]>();
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let current = true;
    void engine.reports().then(
      (rows) => {
        if (current) setRuns(rows);
      },
      (error: unknown) => {
        if (current) setProblem(errorText(error, "Reports unavailable."));
      },
    );
    return () => {
      current = false;
    };
  }, []);
  return (
    <section className="detail-view">
      <div className="detail-inner">
        <span className="eyebrow">
          <Database size={14} /> Model evaluations
        </span>
        <h2>Benchmarks</h2>
        <p>Results of the evaluations shipped with this version.</p>
        {problem && <p role="alert">{problem}</p>}
        {!runs && !problem && <p role="status">Loading reports…</p>}
        {runs?.length === 0 && <p>No benchmark reports available.</p>}
        {runs && runs.length > 0 && (
          <div
            className="audit-table"
            tabIndex={0}
            aria-label="Benchmark results"
          >
            <table>
              <thead>
                <tr>
                  <th>Report</th>
                  <th>Profile</th>
                  <th>Run</th>
                  <th>Passed</th>
                  <th>Errors</th>
                  <th>Truncated</th>
                  <th>Mean latency</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.source}>
                    <td>
                      <strong>{run.label}</strong>
                      <small>{run.source}</small>
                    </td>
                    <td>{run.profile ?? "—"}</td>
                    <td>{run.total}</td>
                    <td>{run.passed}</td>
                    <td>{run.errors}</td>
                    <td>{run.truncated}</td>
                    <td>
                      {run.latency === null
                        ? "—"
                        : `${run.latency.toLocaleString("en-US")} s`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
