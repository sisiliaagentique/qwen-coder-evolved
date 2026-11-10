import { Activity, Database, LockKeyhole, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import {
  engine,
  errorText,
  type BenchmarkRun,
  type ModelStatus,
} from "./engine";
import { DecisionBadge } from "./Inspector";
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
          <Activity size={14} /> Traçabilité
        </span>
        <h2>Journal d’audit</h2>
        <p>
          {native
            ? "Décisions des outils de l’agent dans les conversations de cette session."
            : "Décisions et résultats des appels d’outils simulés, toutes conversations confondues."}
        </p>
        <div className="audit-controls">
          <label>
            Décision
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
                  {option === "all" ? "Toutes" : option}
                </option>
              ))}
            </select>
          </label>
          <span>
            {events.length} événement{events.length === 1 ? "" : "s"}
          </span>
        </div>
        {events.length === 0 ? (
          <div className="settings-card panel-empty">
            Aucun événement pour ce filtre.
          </div>
        ) : (
          <div
            className="audit-table"
            tabIndex={0}
            aria-label="Résultats d’audit"
          >
            <table>
              <thead>
                <tr>
                  <th>Outil et cible</th>
                  <th>Conversation</th>
                  <th>Décision</th>
                  <th>Durée</th>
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
          <ShieldCheck size={15} /> Application locale
        </span>
        <h2>Paramètres</h2>
        <p>
          {native
            ? "Connexion au moteur local et état du modèle."
            : "Configuration et scénarios de la démonstration."}
        </p>
        <section className="settings-card">
          <div className="settings-title">
            <Database size={17} />
            <h3>{native ? "Modèle local" : "Modèle de démonstration"}</h3>
          </div>
          {native ? (
            <>
              <dl>
                <div>
                  <dt>Modèle</dt>
                  <dd>{status?.model ?? "—"}</dd>
                </div>
                <div>
                  <dt>Profil du chat simple</dt>
                  <dd>{status?.profile ?? "—"}</dd>
                </div>
                <div>
                  <dt>Contexte chargé</dt>
                  <dd>
                    {status?.context
                      ? `${status.context.toLocaleString("fr-FR")} jetons`
                      : "—"}
                  </dd>
                </div>
                <div>
                  <dt>Connexion à LM Studio</dt>
                  <dd>
                    {checking
                      ? "Vérification…"
                      : status?.loaded
                        ? "Connecté"
                        : status
                          ? "Modèle disponible, en attente de chargement"
                          : "Indisponible"}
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
                Vérifier la connexion
              </button>
            </>
          ) : (
            <>
              <dl>
                <div>
                  <dt>Modèle affiché</dt>
                  <dd>{model}</dd>
                </div>
                <div>
                  <dt>Profil de l’exemple</dt>
                  <dd>
                    <code>code</code>
                  </dd>
                </div>
                <div>
                  <dt>Connexion à LM Studio</dt>
                  <dd>Indisponible dans ce lot</dd>
                </div>
              </dl>
              <label className="scenario-label">
                Scénario de démo
                <select
                  value={unavailable ? "unavailable" : "normal"}
                  onChange={(event) =>
                    onSetUnavailable(event.target.value === "unavailable")
                  }
                >
                  <option value="normal">Réponses simulées</option>
                  <option value="unavailable">Modèle indisponible</option>
                </select>
              </label>
            </>
          )}
        </section>
        <section className="settings-card">
          <div className="settings-title">
            <LockKeyhole size={17} />
            <h3>Permissions et intégrations</h3>
          </div>
          <dl>
            <div>
              <dt>Mode affiché</dt>
              <dd>Lecture seule</dd>
            </div>
            <div>
              <dt>Diffs, écritures et commandes</dt>
              <dd>Prévus</dd>
            </div>
            <div>
              <dt>
                {native
                  ? "Mémoire, RAG et MCP"
                  : "Benchmarks, mémoire, RAG et MCP"}
              </dt>
              <dd>Prévus</dd>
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
        if (current) setProblem(errorText(error, "Rapports indisponibles."));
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
          <Database size={14} /> Évaluations du modèle
        </span>
        <h2>Benchmarks</h2>
        <p>Résultats des évaluations fournies avec cette version.</p>
        {problem && <p role="alert">{problem}</p>}
        {!runs && !problem && <p role="status">Chargement des rapports…</p>}
        {runs?.length === 0 && <p>Aucun rapport de benchmark disponible.</p>}
        {runs && runs.length > 0 && (
          <div
            className="audit-table"
            tabIndex={0}
            aria-label="Résultats des benchmarks"
          >
            <table>
              <thead>
                <tr>
                  <th>Rapport</th>
                  <th>Profil</th>
                  <th>Exécutées</th>
                  <th>Réussies</th>
                  <th>Erreurs</th>
                  <th>Tronquées</th>
                  <th>Latence moyenne</th>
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
                        : `${run.latency.toLocaleString("fr-FR")} s`}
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
