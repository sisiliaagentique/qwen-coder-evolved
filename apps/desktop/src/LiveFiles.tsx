import {
  ArrowUp,
  FileText,
  Folder,
  LockKeyhole,
  Search,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { engine, errorText } from "./engine";

type Preview = { path: string; text: string; nextLine: number | null };
type Tab = "files" | "search" | "git";

export function LiveFiles({ id, tab }: { id: string; tab: Tab }) {
  const [folder, setFolder] = useState(".");
  const [listing, setListing] =
    useState<Awaited<ReturnType<typeof engine.list>>>();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [fileRequest, setFileRequest] = useState<{
    path: string;
    line: number;
  }>();
  const [busy, setBusy] = useState(tab !== "search");
  const [message, setMessage] = useState("");
  const [fileError, setFileError] = useState("");

  useEffect(() => {
    let current = true;
    if (tab === "search") return;
    const operation = tab === "git" ? engine.git(id) : engine.list(id, folder);
    void operation.then(
      (value) => {
        if (!current) return;
        if (typeof value === "string") setResult(value);
        else setListing(value);
        setBusy(false);
      },
      (error: unknown) => {
        if (!current) return;
        setMessage(errorText(error, "Reading unavailable."));
        setBusy(false);
      },
    );
    return () => {
      current = false;
    };
  }, [folder, id, tab]);

  useEffect(() => {
    if (!fileRequest) return;
    let current = true;
    void engine.read(id, fileRequest.path, fileRequest.line).then(
      (value) => {
        if (current) setPreview({ path: fileRequest.path, ...value });
      },
      (error: unknown) => {
        if (current) setFileError(errorText(error, "Preview unavailable."));
      },
    );
    return () => {
      current = false;
    };
  }, [fileRequest, id]);

  function openFolder(path: string) {
    setListing(undefined);
    setBusy(true);
    setMessage("");
    setPreview(undefined);
    setFileRequest(undefined);
    setFileError("");
    setFolder(path);
  }

  function openFile(path: string, line: number) {
    setFileError("");
    setPreview(undefined);
    setFileRequest({ path, line });
  }

  async function find() {
    if (!query.trim() || busy) return;
    setBusy(true);
    setMessage("");
    setResult("");
    try {
      setResult(await engine.search(id, query));
    } catch (error) {
      setMessage(errorText(error, "Search unavailable."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="file-browser">
        {tab === "files" && (
          <>
            <div className="section-caption live-directory">
              {folder !== "." && (
                <button
                  type="button"
                  className="icon-button"
                  aria-label="Parent folder"
                  onClick={() =>
                    openFolder(folder.split("/").slice(0, -1).join("/") || ".")
                  }
                >
                  <ArrowUp size={15} />
                </button>
              )}
              <h3 title={folder}>{folder === "." ? "File tree" : folder}</h3>
              {listing && (
                <span className="caption-note">
                  {listing.entries.length}
                  {listing.truncated && "+"}
                </span>
              )}
            </div>
            {listing?.entries.length === 0 && (
              <p className="panel-empty">Empty folder.</p>
            )}
            <ul className="file-tree">
              {listing?.entries.map((entry) => (
                <li key={entry.path}>
                  <button
                    type="button"
                    className="tree-file"
                    title={entry.path}
                    onClick={() =>
                      entry.folder
                        ? openFolder(entry.path)
                        : openFile(entry.path, 1)
                    }
                  >
                    {entry.folder ? (
                      <Folder size={15} />
                    ) : (
                      <FileText size={15} />
                    )}
                    <span>{entry.name}</span>
                  </button>
                </li>
              ))}
            </ul>
            {listing?.truncated && (
              <p className="panel-empty">
                The list is limited to the first entries found.
              </p>
            )}
          </>
        )}
        {tab === "search" && (
          <form
            className="context-search live-search"
            onSubmit={(event) => {
              event.preventDefault();
              void find();
            }}
          >
            <label className="search-input">
              <Search size={15} />
              <input
                type="search"
                aria-label="Search the folder"
                placeholder="Text to search for…"
                maxLength={200}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <button
              className="secondary-button"
              type="submit"
              disabled={!query.trim() || busy}
            >
              Search
            </button>
          </form>
        )}
        {busy && (
          <p className="panel-empty" role="status">
            Loading…
          </p>
        )}
        {message && (
          <p className="panel-empty" role="alert">
            {message}
          </p>
        )}
        {result && (
          <pre className="live-output" tabIndex={0}>
            {result}
          </pre>
        )}
      </div>
      {fileRequest && (
        <section className="file-preview" aria-label="File preview">
          <div>
            <LockKeyhole size={13} />
            <span title={fileRequest.path}>{fileRequest.path}</span>
            <button
              className="icon-button"
              type="button"
              title="Close preview"
              aria-label="Close preview"
              onClick={() => {
                setFileRequest(undefined);
                setPreview(undefined);
                setFileError("");
              }}
            >
              <X size={14} />
            </button>
          </div>
          {preview ? (
            <pre tabIndex={0}>{preview.text}</pre>
          ) : (
            <p
              className="file-preview-note"
              role={fileError ? "alert" : "status"}
            >
              {fileError || "Loading…"}
            </p>
          )}
          {preview?.nextLine && (
            <button
              type="button"
              className="secondary-button file-next"
              onClick={() => openFile(preview.path, preview.nextLine ?? 1)}
            >
              Next lines
            </button>
          )}
        </section>
      )}
    </>
  );
}
