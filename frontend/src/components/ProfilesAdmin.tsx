import { useEffect, useState } from "react";
import { api, errorMessage, formatTimestamp, type ProfileFileSummary } from "../api/client";

const NEW_FILE_SUFFIX = `schema_version: 1
collector: snmp
inherits: generic-snmp
match:
  sysDescr_regex: "^Vendor "
`;

function templateFor(filename: string): string {
  const profileName = filename.replace(/\.(yaml|yml|json)$/i, "");
  return `name: ${profileName}\n${NEW_FILE_SUFFIX}`;
}

function ProfilesAdmin() {
  const [files, setFiles] = useState<ProfileFileSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [savedContent, setSavedContent] = useState("");
  const [newName, setNewName] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const loadFiles = async () => {
    const { data, error: loadError } = await api.GET("/api/v1/profiles/files");
    if (loadError) {
      setError(`Could not load profile files: ${errorMessage(loadError)}`);
      setLoading(false);
      return;
    }
    setFiles(data);
    setLoading(false);
    return data;
  };

  useEffect(() => {
    void loadFiles();
  }, []);

  const openFile = async (name: string) => {
    const { data, error: loadError } = await api.GET(
      "/api/v1/profiles/files/{filename}",
      { params: { path: { filename: name } } },
    );
    if (loadError) {
      setError(`Could not open ${name}: ${errorMessage(loadError)}`);
      return;
    }
    setSelected(name);
    setContent(data.content);
    setSavedContent(data.content);
    setError(null);
    setMessage(null);
  };

  const saveFile = async () => {
    if (!selected) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    const { data, error: saveError } = await api.PUT(
      "/api/v1/profiles/files/{filename}",
      {
        params: { path: { filename: selected } },
        body: { content },
      },
    );
    setSaving(false);
    if (saveError) {
      setError(`${selected}: ${errorMessage(saveError)}`);
      return;
    }
    setSavedContent(content);
    setMessage(
      `${data.name} saved and validated. The API reloaded; the poller picks it up on its next tick.`,
    );
    await loadFiles();
  };

  const createFile = async () => {
    const name = newName.trim();
    if (!name) return;
    setSelected(name);
    setContent(templateFor(name));
    setSavedContent("");
    setNewName("");
    setError(null);
    setMessage("New file loaded into the editor. Save it to validate and write it.");
  };

  const removeFile = async () => {
    if (!selected) return;
    if (!window.confirm(`Delete ${selected} from the profile directory?`)) return;
    setError(null);
    setMessage(null);
    const { error: deleteError } = await api.DELETE(
      "/api/v1/profiles/files/{filename}",
      { params: { path: { filename: selected } } },
    );
    if (deleteError) {
      setError(`${selected}: ${errorMessage(deleteError)}`);
      return;
    }
    const remaining = await loadFiles();
    setSelected(null);
    setContent("");
    setSavedContent("");
    setMessage(
      remaining && remaining.length > 0
        ? `${selected} deleted.`
        : "Profile directory is empty; add the baseline generic-snmp.yaml.",
    );
  };

  const dirty = selected !== null && content !== savedContent;

  return (
    <section className="page-section">
      <div className="intro">
        <p className="eyebrow">
          ADMINISTRATION <span> / </span> PROFILES
        </p>
        <h1>Device profile files.</h1>
        <p className="subtitle">
          Admin-only editor for the YAML profiles mounted into the API and
          poller. Saves are validated as a complete set before they are written
          and never contain secrets.
        </p>
      </div>

      {error && <p className="banner banner-error">{error}</p>}
      {message && <p className="banner">{message}</p>}

      <div className="profile-editor">
        <aside className="profile-files">
          {loading ? (
            <p className="muted">Loading files…</p>
          ) : (
            <ul>
              {files.map((file) => (
                <li key={file.name}>
                  <button
                    className={`link-button ${selected === file.name ? "profile-file-active" : ""}`}
                    onClick={() => void openFile(file.name)}
                  >
                    {file.name}
                  </button>
                  <span className="device-host">
                    {file.size_bytes} B · {formatTimestamp(file.updated_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <div className="profile-new">
            <label>
              New file
              <input
                value={newName}
                onChange={(event) => setNewName(event.target.value)}
                placeholder="lab-switch.yaml"
              />
            </label>
            <button className="button" onClick={() => void createFile()}>
              Add file
            </button>
          </div>
        </aside>

        <div className="profile-content">
          {selected ? (
            <>
              <div className="section-heading">
                <h2>{selected}</h2>
                <div className="row-actions">
                  <button
                    className="button button-primary"
                    disabled={saving || !dirty}
                    onClick={() => void saveFile()}
                  >
                    {saving ? "Validating…" : "Save and validate"}
                  </button>
                  <button
                    className="button button-quiet link-danger"
                    onClick={() => void removeFile()}
                  >
                    Delete file
                  </button>
                </div>
              </div>
              <textarea
                className="profile-textarea"
                value={content}
                onChange={(event) => setContent(event.target.value)}
                spellCheck={false}
                aria-label="Profile YAML"
              />
            </>
          ) : (
            <p className="muted">
              Select a profile file to edit, or add a new one.
            </p>
          )}
        </div>
      </div>
    </section>
  );
}

export default ProfilesAdmin;
