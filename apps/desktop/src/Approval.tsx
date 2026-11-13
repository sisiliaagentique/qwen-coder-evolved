import { Check, MessageSquareWarning, ShieldAlert, X } from "lucide-react";
import { useState } from "react";
import type { ApprovalRequest } from "./types";

interface ApprovalProps {
  request: ApprovalRequest;
  onDecide: (approve: boolean, comment: string) => void;
}

/** Demande de validation humaine : rien n'est écrit ni exécuté avant un clic explicite sur « Appliquer ». */
export function ApprovalPanel({ request, onDecide }: ApprovalProps) {
  const [comment, setComment] = useState("");
  const [commenting, setCommenting] = useState(false);
  const isCommand = request.kind === "command";

  return (
    <section
      className="approval"
      role="alertdialog"
      aria-label="Validation requise"
      aria-describedby="approval-summary"
    >
      <header className="approval-head">
        <ShieldAlert size={16} />
        <strong>
          {isCommand ? "Commande à valider" : "Modification à valider"}
        </strong>
        <span id="approval-summary">{request.summary}</span>
      </header>
      {isCommand ? (
        <div className="approval-command">
          <code>{request.summary}</code>
          <p>Motif : {request.reason}</p>
          {request.network && (
            <p className="approval-warning">
              ⚠ Cette commande aura accès au réseau.
            </p>
          )}
          {request.destructive && (
            <p className="approval-warning">
              ⚠ Commande destructive : vérifie ce qui sera supprimé ou réécrit.
            </p>
          )}
        </div>
      ) : (
        <>
          {request.op === "overwrite" && (
            <p className="approval-warning">
              ⚠ Remplacement complet d’un fichier existant.
            </p>
          )}
          {(request.notes ?? []).map((note) => (
            <p className="approval-note" key={note}>
              {note}
            </p>
          ))}
          <pre className="approval-diff" aria-label="Diff proposé">
            {(request.diff ?? "").split("\n").map((line, index) => (
              <span
                key={index}
                className={
                  line.startsWith("+") && !line.startsWith("+++")
                    ? "diff-add"
                    : line.startsWith("-") && !line.startsWith("---")
                      ? "diff-del"
                      : line.startsWith("@@")
                        ? "diff-hunk"
                        : undefined
                }
              >
                {line + "\n"}
              </span>
            ))}
          </pre>
        </>
      )}
      {commenting && (
        <textarea
          className="approval-comment"
          aria-label="Commentaire pour le modèle"
          placeholder="Explique au modèle ce qu’il doit changer…"
          maxLength={500}
          value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
      )}
      <div className="approval-actions">
        <button className="primary-button" onClick={() => onDecide(true, "")}>
          <Check size={14} /> {isCommand ? "Exécuter" : "Appliquer"}
        </button>
        <button
          className="secondary-button"
          onClick={() => onDecide(false, "")}
        >
          <X size={14} /> Refuser
        </button>
        {commenting ? (
          <button
            className="secondary-button"
            disabled={!comment.trim()}
            onClick={() => onDecide(false, comment.trim())}
          >
            <MessageSquareWarning size={14} /> Refuser avec ce commentaire
          </button>
        ) : (
          <button
            className="secondary-button"
            onClick={() => setCommenting(true)}
          >
            <MessageSquareWarning size={14} /> Refuser et commenter
          </button>
        )}
      </div>
    </section>
  );
}
