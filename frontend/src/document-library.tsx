import { canEdit } from "./roles";
import { systemText, t } from "./i18n";
import React, { useContext, useEffect, useState } from "react";

import { Check, ChevronRight, File, FileSearch, FolderOpen, Layers3, Plus, Search, Trash2, RotateCcw } from "lucide-react";

import { api, errorText, useWorkspaceApi, WorkspaceContext } from "./api";

import { Version, Doc, DocumentAction, dateLabel } from "./models";
import { Spinner, Modal } from "./ui";
import { Workspace } from "./workspace";

export function DocumentLibrary({
  docs,
  onClose,
  onOpen,
  onUpload,
  onChanged,
  onOCR,
  onResume,
}: {
  docs: Doc[];
  onClose: () => void;
  onOpen: (d: Doc) => void;
  onUpload: () => void;
  onChanged: (document: Doc, action: DocumentAction) => Promise<void>;
  onOCR: (versionId: string) => Promise<void>;
  onResume: (document: Doc) => void;
}) {
  const { api } = useWorkspaceApi();
  const workspace = useContext(WorkspaceContext)!;
  const writable = canEdit(workspace.role);
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<"active" | "trash">("active");
  const [trash, setTrash] = useState<Doc[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmation, setConfirmation] = useState<{ document: Doc; action: "trash" | "permanent" } | null>(null);
  const [confirmTitle, setConfirmTitle] = useState("");
  const refreshTrash = async () => {
    const loaded = await api<Doc[]>("/documents?trashed=true");
    setTrash(loaded);
    return loaded;
  };
  useEffect(() => {
    refreshTrash().catch(e => setError(errorText(e))).finally(() => setLoading(false));
  }, []);
  const perform = async (document: Doc, action: DocumentAction) => {
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/documents/${document.id}/${action}`, {
        method: action === "permanent" ? "DELETE" : "POST",
        ...(action === "permanent" ? { body: JSON.stringify({ confirm_title: confirmTitle }) } : {}),
      });
      setConfirmation(null); setConfirmTitle("");
      setTrash(old => action === "trash"
        ? [...old.filter(d => d.id !== document.id), { ...document, deleted_at: new Date().toISOString() }]
        : old.filter(d => d.id !== document.id));
      setNotice(action === "trash" ? "Dokument mit allen Versionen in den Papierkorb verschoben."
        : action === "restore" ? "Dokument mit allen Versionen wiederhergestellt." : "Dokument endgültig gelöscht.");
      try { await onChanged(document, action); await refreshTrash(); }
      catch { setError("Die Änderung wurde gespeichert. Die Ansicht konnte nicht vollständig aktualisiert werden. Bitte lade die App neu."); }
    } catch (e) {
      setError(errorText(e));
      // A partially completed permanent deletion stays in the bin and can be retried.
      try {
        const loaded = await refreshTrash();
        if (loaded.find(d => d.id === document.id)?.purge_pending) await onChanged(document, "permanent");
      } catch { /* retain the action error */ }
    } finally { setBusy(false); }
  };
  const confirm = (document: Doc, action: "trash" | "permanent") => {
    setConfirmation({ document, action }); setConfirmTitle(""); setError(""); setNotice("");
  };
  const filtered = (tab === "active" ? docs : trash).filter((d) =>
    d.title.toLocaleLowerCase().includes(search.toLocaleLowerCase()),
  );
  return (
    <Modal
      title={t("Deine Dokumente")}
      subtitle={t("{0} · Originale und alle Versionen", { 0: workspace.name })}
      onClose={() => { if (!busy) onClose(); }}
      wide
    >
      <div className="library-tabs" aria-label={t("Dokumentablage")}>
        <button className={tab === "active" ? "active" : ""} aria-pressed={tab === "active"} disabled={busy}
          onClick={() => { setTab("active"); setSearch(""); setConfirmation(null); setNotice(""); }}>
          <FolderOpen size={16} />{t("Archiv")} <span>{docs.length}</span>
        </button>
        <button className={tab === "trash" ? "active" : ""} aria-pressed={tab === "trash"} disabled={busy}
          onClick={() => { setTab("trash"); setSearch(""); setConfirmation(null); setNotice(""); }}>
          <Trash2 size={16} />{t("Papierkorb")} <span>{loading ? "…" : trash.length}</span>
        </button>
      </div>
      <div className="library-tools">
        <div className="search-input">
          <Search size={17} />
          <input
            aria-label={t("Dokumente suchen")}
            placeholder={tab === "active" ? t("Nach Titel suchen …") : t("Im Papierkorb suchen …")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            disabled={busy}
          />
        </div>
        {writable && <button className="primary" disabled={busy} onClick={onUpload}>
          <Plus size={17} /> {t("Hinzufügen")} </button>}
      </div>
      {tab === "trash" && <p className="trash-help"> {t("Dokumente im Papierkorb werden nicht für Antworten verwendet. Wiederherstellen bringt alle Versionen zurück.")} {workspace.role !== "owner" && t(" Endgültig löschen kann nur der Workspace-Eigentümer.")}
      </p>}
      {writable && confirmation && <section className="delete-confirmation" aria-label={t("Löschen bestätigen")}>
        <h3>{confirmation.action === "trash" ? t("In den Papierkorb verschieben?") : t("Unwiderruflich löschen?")}</h3>
        <p><strong>{confirmation.document.title}</strong> · {t(confirmation.document.version_count === 1 ? "{0} Version" : "{0} Versionen", { 0: confirmation.document.version_count })}</p>
        {confirmation.action === "trash" ? <p> {t("Das Dokument verschwindet für alle Mitglieder aus dem Archiv und der KI-Suche. Du kannst es im Papierkorb wiederherstellen.")} </p> : <>
          <p>{t("Alle Dateien, Versionen und Suchdaten werden dauerhaft entfernt. Alte Chatantworten bleiben lesbar; die Quellen lassen sich nicht mehr öffnen. Vorhandene Sicherungen bleiben unverändert.")}</p>
          <label>{t("Dokumenttitel zur Bestätigung")}<input value={confirmTitle} disabled={busy} autoComplete="off"
            onChange={e => setConfirmTitle(e.target.value)} placeholder={confirmation.document.title} /></label>
        </>}
        <p className="workspace-help">{t("Bei Importen aus einem Eingangsordner bleibt die Quelldatei unverändert. Raypage fügt sie nach dem Löschen nicht automatisch wieder ein. Ein erneuter Upload ist möglich.")}</p>
        <div className="confirmation-actions">
          <button className="secondary" disabled={busy} onClick={() => setConfirmation(null)}>{t("Abbrechen")}</button>
          <button className="danger-button" disabled={busy || (confirmation.action === "permanent" && confirmTitle !== confirmation.document.title)}
            onClick={() => perform(confirmation.document, confirmation.action)}>
            {busy ? <Spinner /> : <Trash2 size={16} />}
            {confirmation.action === "trash" ? t("In Papierkorb verschieben") : t("Endgültig löschen")}
          </button>
        </div>
      </section>}
      {error && <div className="error-box" role="alert">{systemText(error)}</div>}
      {notice && <p className="library-notice" role="status"><Check size={16} />{systemText(notice)}</p>}
      <div className="document-list">
        {filtered.map((d) => (
          <div className="document-entry" key={d.id}>
          {tab === "active" ? <button className="document-row" disabled={busy} onClick={() => onOpen(d)}>
            <span className="file-tile">
              <File size={22} />
            </span>
            <span className="document-name">
              <strong>{d.title}</strong>
              <small>
                {t(d.latest_version.page_count === 1 ? "{0} Seite" : "{0} Seiten", { 0: d.latest_version.page_count })} ·{" "}
                {dateLabel(d.latest_version.created_at)}
              </small>
            </span>
            <span className="version-count">
              <Layers3 size={14} />
              {t(d.version_count === 1 ? "{0} Version" : "{0} Versionen", { 0: d.version_count })}
            </span>
            <ChevronRight size={17} />
          </button> : <div className="document-row trash-document">
            <span className="file-tile"><File size={22} /></span>
            <span className="document-name"><strong>{d.title}</strong>
              <small>{t(d.version_count === 1 ? "{0} Version" : "{0} Versionen", { 0: d.version_count })} {t("· Im Papierkorb seit")} {d.deleted_at ? dateLabel(d.deleted_at) : t("heute")}</small>
              {d.purge_pending && <small className="pending-purge">{t("Die Löschung ist unvollständig. Bitte setze sie fort. Eine Wiederherstellung ist nicht mehr möglich.")}</small>}
            </span>
          </div>}
          {writable && <div className="document-actions">
            {tab === "active" ? <>
              {(d.capture_pending || d.capture_required) && <button className="text-button" disabled={busy || !!confirmation}
                onClick={() => onResume(d)}>{t("Erfassung fortsetzen")}</button>}
              <button className="text-button" disabled={busy || !!confirmation || !!d.capture_pending}
                aria-label={t("„{0}“: Texterkennung erneuern", { 0: d.title })}
                title={d.capture_pending ? t("Zuerst die Dokumenterfassung abschließen") : t("Neueste Version erneut erkennen · läuft als Job")}
                onClick={async () => {
                  setBusy(true); setError("");
                  try { await onOCR(d.latest_version.id); }
                  catch (e) { setError(errorText(e)); }
                  finally { setBusy(false); }
                }}><FileSearch size={16} /><span>{t("Texterkennung erneuern")}</span></button>
              <button className="icon-button trash-action" disabled={busy}
              aria-label={t("„{0}“ in Papierkorb verschieben", { 0: d.title })} title={t("In Papierkorb verschieben")} onClick={() => confirm(d, "trash")}>
              <Trash2 size={17} />
            </button></> : <>
              <button className="text-button" disabled={busy || d.purge_pending} onClick={() => perform(d, "restore")}
                aria-label={t("„{0}“ wiederherstellen", { 0: d.title })}><RotateCcw size={15} />{t("Wiederherstellen")}</button>
              {workspace.role === "owner" && <button className="text-button trash-action" disabled={busy}
                aria-label={t("„{0}“ endgültig löschen", { 0: d.title })} onClick={() => confirm(d, "permanent")}>
                <Trash2 size={15} />{d.purge_pending ? t("Löschen fortsetzen") : t("Endgültig löschen")}
              </button>}
            </>}
          </div>}
          </div>
        ))}
        {tab === "trash" && loading && <p className="list-empty" role="status">{t("Papierkorb wird geladen …")}</p>}
        {!filtered.length && !(tab === "trash" && loading) && (
          <div className="list-empty">
            <FolderOpen size={32} />
            <p>
              {search
                ? t("Kein Dokument mit diesem Titel.")
                : tab === "trash" ? t("Der Papierkorb ist leer.") : t("Dein Archiv wartet auf die ersten Dokumente.")}
            </p>
          </div>
        )}
      </div>
    </Modal>
  );
}

