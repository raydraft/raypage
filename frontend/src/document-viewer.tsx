import { systemText, t } from "./i18n";
import React, { useContext, useEffect, useState } from "react";

import { Check, ChevronDown, ChevronLeft, ChevronRight, File, FileSearch, FolderOpen, History, Plus, Search, Upload, X, ExternalLink, PanelRight } from "lucide-react";

import { api, errorText, useWorkspaceApi, WorkspaceContext } from "./api";

import { Version, Doc, Selection, Page, dateLabel } from "./models";
import { Spinner } from "./ui";

import { canEdit } from "./roles";

export function Viewer({
  selection,
  revision = 0,
  docs,
  onSelect,
  onUpload,
  onLibrary,
  onRefresh,
}: {
  selection: Selection | null;
  revision?: number;
  docs: Doc[];
  onSelect: (s: Selection | null) => void;
  onUpload: (documentId?: string) => void;
  onLibrary: () => void;
  onRefresh: () => Promise<void>;
}) {
  const writable = canEdit(useContext(WorkspaceContext)!.role);
  const { api, fileUrl } = useWorkspaceApi();
  const [page, setPage] = useState<Page | null>(null),
    [versions, setVersions] = useState<Version[]>([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [showHistory, setShowHistory] = useState(false),
    [highlight, setHighlight] = useState(true),
    [imageFailed, setImageFailed] = useState(false),
    [retryBusy, setRetryBusy] = useState(false),
    [retryNotice, setRetryNotice] = useState("");
  const document = docs.find((d) => d.id === selection?.documentId),
    version = versions.find((v) => v.id === selection?.versionId);
  useEffect(() => {
    if (!selection) {
      setVersions([]);
      return;
    }
    const abort = new AbortController();
    api<Version[]>(`/documents/${selection.documentId}/versions`, {
      signal: abort.signal,
    })
      .then(setVersions)
      .catch((e) => {
        if (!abort.signal.aborted) setError(errorText(e));
      });
    return () => abort.abort();
  }, [selection?.documentId, document?.latest_version.id, document?.latest_version.index_status, api]);
  useEffect(() => {
    setPage(null);
    setError("");
    setImageFailed(false);
    if (!selection) return;
    const abort = new AbortController();
    setBusy(true);
    api<Page>(`/versions/${selection.versionId}/pages/${selection.page}`, {
      signal: abort.signal,
    })
      .then(setPage)
      .catch((e) => {
        if (!abort.signal.aborted) setError(errorText(e));
      })
      .finally(() => {
        if (!abort.signal.aborted) setBusy(false);
      });
    return () => abort.abort();
  }, [selection?.versionId, selection?.page, document?.latest_version.index_status, revision, api]);
  const citation = selection?.citation;
  const reindex = async () => {
    if (!selection || !writable) return;
    setRetryBusy(true);
    setRetryNotice("");
    try {
      const result = await api<{ index_status: string; warning?: string }>(
        `/versions/${selection.versionId}/reindex`,
        { method: "POST" },
      );
      await onRefresh();
      setRetryNotice(result.warning || "Die Suche wurde aktualisiert.");
    } catch (e) {
      setRetryNotice(errorText(e));
    } finally {
      setRetryBusy(false);
    }
  };
  return (
    <section
      className={"viewer " + (!selection ? "viewer-empty" : "")}
      aria-label={t("Dokumentansicht")}
    >
      <div className="panel-heading">
        <div className="panel-label">
          <PanelRight size={17} />
          <span>{t("Dokumentansicht")}</span>
        </div>
        {selection ? (
          <button className="text-button" onClick={() => onSelect(null)}>
            <X size={16} /> {t("Schließen")} </button>
        ) : null}
      </div>
      {!selection ? (
        <div className="document-placeholder">
          <div className="document-placeholder-icon" aria-hidden="true">
            <FileSearch size={32} strokeWidth={1.4} />
          </div>
          <h2>{t("Original und Belege")}</h2>
          <p> {t("Öffne eine Quelle aus dem Chat, um die Textstelle im Original zu prüfen.")} </p>
          <button className="secondary" onClick={onLibrary}>
            <FolderOpen size={17} /> {t("Dokumente ansehen")} </button>
          {writable && <button className="text-button" onClick={() => onUpload()}>
            <Plus size={15} />
            {docs.length
              ? t("Weiteres Dokument hochladen")
              : t("Erstes Dokument hochladen")}
          </button>}
        </div>
      ) : (
        <>
          <div className="document-toolbar">
            <div className="document-title">
              <span className="mini-file">
                <File size={20} />
              </span>
              <div>
                <h2>{document?.title || citation?.title || t("Dokument")}</h2>
                <p>{version?.filename || t("Originaldokument")}</p>
              </div>
            </div>
            <div className="document-options">
              <button
                className={"version-toggle " + (showHistory ? "active" : "")}
                onClick={() => setShowHistory(!showHistory)}
              >
                <History size={15} />
                Version {version?.number || citation?.version || "…"}
                <ChevronDown size={14} />
              </button>
              <a
                className="icon-button"
                href={fileUrl(`/api/versions/${selection.versionId}/file`)}
                target="_blank"
                rel="noreferrer"
                title={t("Original öffnen")}
                aria-label={t("Original öffnen")}
              >
                <ExternalLink size={17} />
              </a>
            </div>
          </div>
          {document && (document.sender || document.designation || document.document_date) && <dl className="document-metadata">
            <div><dt>{t("Datum / Zeitraum")}</dt><dd>{document.document_date || t("Nicht angegeben")}</dd></div>
            <div><dt>{t("Bezeichnung")}</dt><dd>{document.designation || t("Nicht angegeben")}</dd></div>
            <div><dt>{t("Absender")}</dt><dd>{document.sender || t("Nicht angegeben")}</dd></div>
          </dl>}
          {showHistory && (
            <div className="version-history">
              <div className="history-heading">
                <strong>{t("Dokumentverlauf")}</strong>
                {writable && <button
                  className="text-button"
                  onClick={() => onUpload(selection.documentId)}
                >
                  <Plus size={14} /> {t("Neue Version")} </button>}
              </div>
              {versions.map((v, i) => (
                <button
                  key={v.id}
                  className={
                    "version-row " +
                    (v.id === selection.versionId ? "selected" : "")
                  }
                  onClick={() =>
                    onSelect({
                      documentId: selection.documentId,
                      versionId: v.id,
                      page: 1,
                    })
                  }
                >
                  <span className="version-node">{v.number}</span>
                  <span>
                    <strong>
                      Version {v.number}
                      {i === 0 && (
                        <span className="latest-tag">{t("Zuletzt hochgeladen")}</span>
                      )}
                    </strong>
                    <small>
                      {v.note || v.filename} · {dateLabel(v.created_at)}
                    </small>
                  </span>
                  {v.id === selection.versionId && <Check size={17} />}
                </button>
              ))}
              {version &&
                !["ready", "indexed"].includes(version.index_status) && (
                  <div className="reindex-notice">
                    <span> {t("Dieses Dokument ist bisher nur per Stichwort durchsuchbar.")} </span>
                    {writable && <button
                      className="text-button"
                      onClick={reindex}
                      disabled={retryBusy}
                    >
                      {retryBusy ? <Spinner /> : <Search size={14} />}{t("Suche erneut aufbauen")} </button>}
                  </div>
                )}
              {retryNotice && (
                <p className="history-note" role="status">
                  {systemText(retryNotice)}
                </p>
              )}
              <p className="history-note"> {t("Die Upload-Reihenfolge ist keine Aussage zur rechtlichen Gültigkeit.")} </p>
            </div>
          )}
          {citation && (
            <div className="source-banner">
              <span className="citation-badge">{citation.id}</span>
              <div>
                <strong>{t("Beleg aus der Antwort")}</strong>
                <p>{t("„{0}“", { 0: citation.quote })}</p>
              </div>
              <button
                className={"highlight-button " + (highlight ? "on" : "")}
                onClick={() => setHighlight(!highlight)}
                title={t("Markierung ein- oder ausblenden")}
                aria-label={t("Markierung ein- oder ausblenden")}
                aria-pressed={highlight}
              >
                <span />
              </button>
            </div>
          )}
          <div className="page-navigation">
            <div>
              <button
                className="icon-button"
                aria-label={t("Vorherige Seite")}
                disabled={selection.page <= 1}
                onClick={() =>
                  onSelect({
                    ...selection,
                    page: selection.page - 1,
                    citation: undefined,
                  })
                }
              >
                <ChevronLeft size={17} />
              </button>
              <span> {t("Seite")} <strong>{selection.page}</strong> {t("von")}{" "}
                {version?.page_count || "…"}
              </span>
              <button
                className="icon-button"
                aria-label={t("Nächste Seite")}
                disabled={!version || selection.page >= version.page_count}
                onClick={() =>
                  onSelect({
                    ...selection,
                    page: selection.page + 1,
                    citation: undefined,
                  })
                }
              >
                <ChevronRight size={17} />
              </button>
            </div>
            <span className="subtle">
              {citation && highlight ? (
                <>
                  <span className="highlight-key" /> {t("Verwendeter Abschnitt")} </>
              ) : (
                t("Originalansicht")
              )}
            </span>
          </div>
          <div className="page-scroll">
            {busy && (
              <div className="viewer-loading">
                <Spinner /> {t("Seite wird geladen …")} </div>
            )}
            {error && (
              <div className="error-box" role="alert">
                {systemText(error)}
              </div>
            )}
            {page && (
              <div
                className="pdf-page"
                style={{ aspectRatio: `${page.width} / ${page.height}` }}
              >
                <img
                  src={page.image_url}
                  alt={t("Seite {0} von {1}", { 0: selection.page, 1: document?.title || t("Dokument") })}
                  onError={() => setImageFailed(true)}
                />
                {imageFailed && (
                  <div className="error-box"> {t("Die Dokumentseite konnte nicht geladen werden. Öffne das Dokument bitte erneut.")} </div>
                )}
                {citation &&
                  highlight &&
                  citation.boxes.map((box, i) => (
                    <div
                      key={i}
                      className="pdf-highlight"
                      style={{
                        left: `${box[0] * 100}%`,
                        top: `${box[1] * 100}%`,
                        width: `${(box[2] - box[0]) * 100}%`,
                        height: `${(box[3] - box[1]) * 100}%`,
                      }}
                    />
                  ))}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}

