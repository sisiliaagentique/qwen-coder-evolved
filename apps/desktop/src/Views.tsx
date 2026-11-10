import { Activity, Database, LockKeyhole, ShieldCheck } from "lucide-react";
import { useState } from "react";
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

export function Audit({ conversations }: { conversations: Conversation[] }) {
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
          Décisions et résultats des appels d’outils simulés, toutes
          conversations confondues.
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
}: {
  model: string;
  unavailable: boolean;
  onSetUnavailable: (unavailable: boolean) => void;
}) {
  return (
    <section className="detail-view">
      <div className="detail-inner">
        <span className="eyebrow">
          <ShieldCheck size={15} /> Application locale
        </span>
        <h2>Paramètres</h2>
        <p>Configuration et scénarios de la démonstration.</p>
        <section className="settings-card">
          <div className="settings-title">
            <Database size={17} />
            <h3>Modèle de démonstration</h3>
          </div>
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
              <dt>Benchmarks, mémoire, RAG et MCP</dt>
              <dd>Prévus</dd>
            </div>
          </dl>
        </section>
      </div>
    </section>
  );
}
