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
      aria-label="Approval required"
      aria-describedby="approval-summary"
    >
      <header className="approval-head">
        <ShieldAlert size={16} />
        <strong>
          {isCommand ? "Command to approve" : "Change to approve"}
        </strong>
        <span id="approval-summary">{request.summary}</span>
      </header>
      {isCommand ? (
        <div className="approval-command">
          <code>{request.summary}</code>
          <p>Reason: {request.reason}</p>
          {request.network && (
            <p className="approval-warning">
              ⚠ This command will have network access.
            </p>
          )}
          {request.destructive && (
            <p className="approval-warning">
              ⚠ Destructive command: check what will be deleted or overwritten.
            </p>
          )}
        </div>
      ) : (
        <>
          {request.op === "overwrite" && (
            <p className="approval-warning">
              ⚠ Full replacement of an existing file.
            </p>
          )}
          {(request.notes ?? []).map((note) => (
            <p className="approval-note" key={note}>
              {note}
            </p>
          ))}
          <pre className="approval-diff" aria-label="Proposed diff">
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
          aria-label="Comment for the model"
          placeholder="Tell the model what to change…"
          maxLength={500}
          value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
      )}
      <div className="approval-actions">
        <button className="primary-button" onClick={() => onDecide(true, "")}>
          <Check size={14} /> {isCommand ? "Run" : "Apply"}
        </button>
        <button
          className="secondary-button"
          onClick={() => onDecide(false, "")}
        >
          <X size={14} /> Deny
        </button>
        {commenting ? (
          <button
            className="secondary-button"
            disabled={!comment.trim()}
            onClick={() => onDecide(false, comment.trim())}
          >
            <MessageSquareWarning size={14} /> Deny with this comment
          </button>
        ) : (
          <button
            className="secondary-button"
            onClick={() => setCommenting(true)}
          >
            <MessageSquareWarning size={14} /> Deny and comment
          </button>
        )}
      </div>
    </section>
  );
}
