import {
  Activity,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileText,
  Folder,
  FolderOpen,
  GitBranch,
  LockKeyhole,
  Search,
  X,
} from "lucide-react";
import { useState, type Ref } from "react";
import { LiveFiles } from "./LiveFiles";
import type {
  ToolDecision,
  ToolEvent,
  Workspace,
  WorkspaceFile,
} from "./types";

const decisionStyles: Record<ToolDecision, string> = {
  autorisé: "success",
  refusé: "danger",
  invalide: "warning",
  erreur: "danger",
  répété: "warning",
};

/** Display labels; the values themselves are the engine protocol and stay unchanged. */
export const decisionLabels: Record<ToolDecision, string> = {
  autorisé: "allowed",
  refusé: "denied",
  invalide: "invalid",
  erreur: "error",
  répété: "repeated",
};

export function DecisionBadge({ decision }: { decision: ToolDecision }) {
  return (
    <span className={`decision decision-${decisionStyles[decision]}`}>
      {decisionLabels[decision]}
    </span>
  );
}

interface TreeNode {
  name: string;
  path: string;
  file?: WorkspaceFile;
  children: TreeNode[];
}

function buildTree(files: WorkspaceFile[]) {
  const root: TreeNode[] = [];
  for (const file of files) {
    const parts = file.path.split("/");
    let siblings = root;
    for (const [index, name] of parts.entries()) {
      let node = siblings.find((item) => item.name === name);
      if (!node) {
        node = {
          name,
          path: parts.slice(0, index + 1).join("/"),
          children: [],
        };
        if (index === parts.length - 1) node.file = file;
        siblings.push(node);
      }
      siblings = node.children;
    }
  }
  return root;
}

function FileIcon({ file }: { file: WorkspaceFile }) {
  return file.language === "markdown" ? (
    <FileText size={15} />
  ) : (
    <FileCode2 className="file-code-icon" size={15} />
  );
}

function FileTree({
  nodes,
  selected,
  onSelect,
  level = 0,
}: {
  nodes: TreeNode[];
  selected: string | undefined;
  onSelect: (file: WorkspaceFile) => void;
  level?: number;
}) {
  return (
    <ul className={`file-tree ${level ? "nested-tree" : ""}`}>
      {nodes.map((node) =>
        node.file ? (
          <li key={node.path}>
            <button
              type="button"
              className={`tree-file ${selected === node.path ? "selected-file" : ""}`}
              title={node.path}
              onClick={() => {
                if (node.file) onSelect(node.file);
              }}
              aria-pressed={selected === node.path}
            >
              <FileIcon file={node.file} />
              <span>{node.name}</span>
            </button>
          </li>
        ) : (
          <li key={node.path}>
            <details open={node.path === "src" || node.path === "src/qce"}>
              <summary>
                <ChevronRight size={13} className="folder-chevron" />
                <Folder size={15} className="closed-folder" />
                <FolderOpen size={15} className="open-folder" />
                <span>{node.name}</span>
              </summary>
              <FileTree
                nodes={node.children}
                selected={selected}
                onSelect={onSelect}
                level={level + 1}
              />
            </details>
          </li>
        ),
      )}
    </ul>
  );
}

const tabs = [
  { id: "files", label: "Files", icon: Folder },
  { id: "search", label: "Search", icon: Search },
  { id: "git", label: "Git", icon: GitBranch },
] as const;

export function Inspector({
  workspace,
  events,
  onClose,
  panelRef,
  inert,
  native,
}: {
  workspace: Workspace;
  events: ToolEvent[];
  onClose: () => void;
  panelRef: Ref<HTMLElement>;
  inert: boolean;
  native: boolean;
}) {
  const [tab, setTab] = useState<(typeof tabs)[number]["id"]>("files");
  const [selected, setSelected] = useState<WorkspaceFile | undefined>(() =>
    workspace.files.find((file) => file.path.endsWith("/policy.py")),
  );
  const [preview, setPreview] = useState(false);
  const [query, setQuery] = useState("");
  const search = query.trim().toLocaleLowerCase();
  const matches = search
    ? workspace.files.filter((file) =>
        `${file.path}\n${file.content}`.toLocaleLowerCase().includes(search),
      )
    : [];

  function openFile(file: WorkspaceFile) {
    setSelected(file);
    setPreview(true);
  }

  return (
    <aside
      className="inspector"
      ref={panelRef}
      inert={inert}
      aria-label="Context panel"
    >
      <div className="inspector-heading">
        <h2>Context</h2>
        <button
          className="icon-button mobile-close"
          type="button"
          title="Close context"
          aria-label="Close context"
          onClick={onClose}
        >
          <X size={17} />
        </button>
      </div>
      <div className="inspector-tabs" role="group" aria-label="Context views">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            aria-pressed={tab === id}
            onClick={() => setTab(id)}
          >
            <Icon size={14} />
            {label}
          </button>
        ))}
      </div>

      <div className="inspector-section file-area">
        {native ? (
          workspace.id === "chat" ? (
            <p className="panel-empty">
              Open a folder to browse its files and check Git.
            </p>
          ) : (
            <LiveFiles key={tab} id={workspace.id} tab={tab} />
          )
        ) : (
          <>
            <div className="file-browser">
              {tab === "files" && (
                <>
                  <div className="section-caption">
                    <ChevronDown size={14} />
                    <h3>File tree</h3>
                    <span className="caption-note">
                      {workspace.files.length} files
                    </span>
                  </div>
                  <FileTree
                    nodes={buildTree(workspace.files)}
                    selected={selected?.path}
                    onSelect={openFile}
                  />
                </>
              )}
              {tab === "search" && (
                <div className="context-search">
                  <label className="search-input">
                    <Search size={15} />
                    <input
                      type="search"
                      aria-label="Search the demo files"
                      placeholder="Name or content…"
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                  </label>
                  {search && matches.length === 0 ? (
                    <p className="panel-empty">No files found.</p>
                  ) : null}
                  {!search && (
                    <p className="panel-empty">
                      Searches the sample workspace files.
                    </p>
                  )}
                  <ul className="search-results">
                    {matches.map((file) => (
                      <li key={file.path}>
                        <button
                          className="tree-file"
                          type="button"
                          onClick={() => openFile(file)}
                        >
                          <FileIcon file={file} />
                          <span>{file.path}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {tab === "git" && (
                <div className="git-summary">
                  <div>
                    <GitBranch size={16} />
                    <strong>{workspace.branch}</strong>
                    <span className="chip">Simulated</span>
                  </div>
                  <p>No changes in the sample repository.</p>
                </div>
              )}
            </div>
            {preview && selected && tab !== "git" && (
              <section className="file-preview" aria-label="File preview">
                <div>
                  <LockKeyhole size={13} />
                  <span title={selected.path}>{selected.path}</span>
                  <button
                    className="icon-button"
                    type="button"
                    title="Close preview"
                    aria-label="Close preview"
                    onClick={() => setPreview(false)}
                  >
                    <X size={14} />
                  </button>
                </div>
                <pre tabIndex={0}>{selected.content}</pre>
              </section>
            )}
          </>
        )}
      </div>

      <div className="inspector-section activity-area">
        <div className="section-caption">
          <Activity size={15} />
          <h3>{native ? "Agent activity" : "Simulated activity"}</h3>
          <span className="counter">{events.length}</span>
        </div>
        {events.length === 0 ? (
          <p className="panel-empty">No actions in this conversation.</p>
        ) : (
          <ol
            className="activity-list"
            aria-label={native ? "Agent actions" : "Simulated actions"}
          >
            {events.slice(-12).map((event) => (
              <li key={event.id}>
                <span
                  className={`timeline-dot timeline-${decisionStyles[event.decision]}`}
                />
                <div className="activity-content">
                  <div>
                    <code>{event.tool}</code>
                    <DecisionBadge decision={event.decision} />
                  </div>
                  <p title={event.subject}>{event.subject}</p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </div>
      <div className="inspector-footer">
        <LockKeyhole size={13} /> Read-only access
      </div>
    </aside>
  );
}
