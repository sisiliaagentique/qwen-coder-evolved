import { Check, Copy } from "lucide-react";
import { isValidElement, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";

function CodeBlock({ children }: { children: ReactNode }) {
  const [copyState, setCopyState] = useState<"idle" | "copied" | "error">(
    "idle",
  );
  const code = isValidElement<{ className?: string; children?: ReactNode }>(
    children,
  )
    ? children.props
    : undefined;
  const language = code?.className?.replace("language-", "") || "texte";
  const source =
    typeof code?.children === "string" ? code.children.trimEnd() : "";

  async function copy() {
    try {
      await navigator.clipboard.writeText(source);
      setCopyState("copied");
    } catch {
      setCopyState("error");
    }
  }

  return (
    <div className="code-block">
      <div className="code-header">
        <span>{language}</span>
        <button
          type="button"
          className="copy-button"
          onClick={copy}
          aria-label="Copier le code"
        >
          {copyState === "copied" ? <Check size={14} /> : <Copy size={14} />}
          <span aria-live="polite">
            {copyState === "copied"
              ? "Copié"
              : copyState === "error"
                ? "Échec de copie"
                : "Copier"}
          </span>
        </button>
      </div>
      <pre>
        <code>
          {source.split("\n").map((line, index) => (
            <span className="code-line" key={index}>
              <span className="line-number" aria-hidden="true">
                {index + 1}
              </span>
              <span>
                {language === "python" ? highlightPython(line) : line}
              </span>
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

function highlightPython(line: string) {
  return line
    .split(/(\b(?:class|def|from|import|return)\b|\b\d+\b|#.*$)/)
    .map((token, index) => {
      if (index % 2 === 0) return token;
      const style = token.startsWith("#")
        ? "code-comment"
        : /^\d/.test(token)
          ? "code-number"
          : "code-keyword";
      return (
        <span className={style} key={index}>
          {token}
        </span>
      );
    });
}

export function SafeMarkdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        skipHtml
        disallowedElements={["img"]}
        components={{
          a: ({ children }) => <span className="inert-link">{children}</span>,
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
