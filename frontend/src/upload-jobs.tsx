import { systemText, t } from "./i18n";
import { useEffect, useRef, useState } from "react";
import { AlertCircle, Check, File, LoaderCircle, Minus, X } from "lucide-react";
import { errorText, useWorkspaceApi } from "./api";
import { randomId } from "./ids";

export type UploadJob = {
  id: string; filename: string; status: "queued" | "running" | "done" | "failed" | "uploading" | "waiting";
  stage: string; page: number; total_pages: number; loaded?: number; total?: number;
  kind?: "upload" | "ocr";
  origin?: "upload" | "inbox"; needs_review?: boolean; split_complete?: boolean;
  result_document_id?: string; result_version_id?: string; is_new_document?: boolean;
  available?: boolean; warning?: string; error?: string;
};
export type UploadOptions = { title?: string; documentId?: string; note?: string };
export const isActive = (job: UploadJob) => !["done", "failed"].includes(job.status);

export function useUploadJobs(onCompleted: (jobs: UploadJob[]) => Promise<void>) {
  const { api, upload } = useWorkspaceApi();
  const [server, setServer] = useState<UploadJob[]>([]);
  const [local, setLocal] = useState<UploadJob[]>([]);
  const [error, setError] = useState("");
  const alive = useRef(true), controllers = useRef(new Set<AbortController>());
  const completed = useRef(new Set<string>());
  const callback = useRef(onCompleted); callback.current = onCompleted;
  const refresh = async () => {
    const jobs = await api<UploadJob[]>("/upload-jobs");
    if (!alive.current) return;
    setServer(jobs); setError("");
    setLocal(old => old.filter(j => !jobs.some(s => s.id === j.id)));
    const fresh = jobs.filter(j => j.status === "done" && !completed.current.has(j.id));
    if (fresh.length) {
      await callback.current(fresh);
      fresh.forEach(j => completed.current.add(j.id));
    }
  };
  useEffect(() => {
    alive.current = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try { await refresh(); }
      catch (e) { if (alive.current) setError(errorText(e)); }
      if (alive.current) timer = setTimeout(poll, 1500);
    };
    void poll();
    return () => { alive.current = false; clearTimeout(timer); controllers.current.forEach(c => c.abort()); };
  }, [api]);
  const jobs = [...local, ...server.filter(s => !local.some(l => l.id === s.id))];
  const transferring = local.some(j => ["waiting", "uploading"].includes(j.status));
  useEffect(() => {
    if (!transferring) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [transferring]);
  const start = (files: File[], options: UploadOptions) => {
    const entries = files.map(file => ({ file, id: randomId() }));
    setLocal(old => [...old, ...entries.map(({ file, id }) => ({ id, filename: file.name,
      status: "waiting" as const, stage: "waiting", page: 0, total_pages: 0, loaded: 0, total: file.size }))]);
    void (async () => {
      for (const { file, id } of entries) {
        if (!alive.current) break;
        const controller = new AbortController(); controllers.current.add(controller);
        const update = (patch: Partial<UploadJob>) => {
          if (alive.current) setLocal(old => old.map(j => j.id === id ? { ...j, ...patch } : j));
        };
        update({ status: "uploading", stage: "uploading" });
        const form = new FormData(); form.append("file", file); form.append("request_id", id);
        if (files.length === 1 && options.title) form.append("title", options.title);
        if (options.documentId) form.append("document_id", options.documentId);
        if (options.note) form.append("note", options.note);
        try {
          const job = await upload<UploadJob>(form, (loaded, total) => update({ loaded, total }), controller.signal);
          if (alive.current) {
            setServer(old => [job, ...old.filter(j => j.id !== id)]);
            setLocal(old => old.filter(j => j.id !== id));
          }
        } catch (e) { update({ status: "failed", stage: "failed", error: errorText(e) }); }
        finally { controllers.current.delete(controller); }
      }
      if (alive.current) void refresh().catch(e => setError(errorText(e)));
    })();
    return entries.map(entry => entry.id);
  };
  const dismiss = async (id: string) => {
    if (local.some(j => j.id === id)) setLocal(old => old.filter(j => j.id !== id));
    else {
      await api(`/upload-jobs/${id}`, { method: "DELETE" });
      if (alive.current) setServer(old => old.filter(j => j.id !== id));
    }
  };
  return { jobs, start, dismiss, refresh, error, transferring, active: jobs.filter(isActive).length };
}

function progress(job: UploadJob) {
  if (job.status === "uploading") return job.total ? Math.min(100, Math.floor(100 * (job.loaded || 0) / job.total)) : 0;
  if (["reading", "ocr"].includes(job.stage) && job.total_pages) return Math.floor(100 * job.page / job.total_pages);
  return null;
}
function label(job: UploadJob, readOnly = false) {
  if (job.status === "waiting") return t("Wartet auf Übertragung");
  if (job.status === "uploading") return progress(job) === 100 ? t("Upload vollständig · wird übernommen …") : t("Hochladen · {0} %", { 0: progress(job) ?? 0 });
  if (job.status === "queued") return t("In der Warteschlange");
  if (job.status === "failed") return t("Verarbeitung fehlgeschlagen");
  if (job.status === "done") return job.split_complete ? t("Aufgeteilt und erfasst") : job.available ? job.needs_review && !readOnly ? t("Bereit zum Prüfen") : t("Abgeschlossen") : t("Abgeschlossen · Dokument nicht mehr im Archiv");
  if (job.stage === "ocr") return t("Texterkennung (OCR) · Seite {0} von {1}", { 0: Math.min(job.page + 1, job.total_pages), 1: job.total_pages });
  if (job.stage === "reading") return job.total_pages ? t("Text einlesen · {0} von {1} Seiten", { 0: job.page, 1: job.total_pages }) : t("Dokument wird geprüft …");
  if (job.stage === "saving") return t("Dokument speichern …");
  return t("Suchindex erstellen …");
}

export function JobPanel({ readOnly = false, jobs, error, transferring, onMinimize, onOpen, onDismiss }: {
  jobs: UploadJob[]; error: string; transferring: boolean; onMinimize: () => void;
  readOnly?: boolean;
  onOpen: (job: UploadJob) => Promise<void>; onDismiss: (id: string) => Promise<void>;
}) {
  const [actionError, setActionError] = useState("");
  const [opening, setOpening] = useState<string>();
  return <div className="job-panel">
    <p className="job-help">{transferring
      ? t("Dateien werden übertragen. Bitte diesen Tab und Workspace bis zum Ende des Uploads geöffnet lassen. Du kannst das Fenster bereits minimieren.")
      : t("Die Verarbeitung läuft im Hintergrund weiter. Du kannst dieses Fenster schließen oder die Seite neu laden.")}</p>
    {(error || actionError) && <div className="error-box" role="alert">{systemText(error || actionError)}</div>}
    {!jobs.length && <p className="job-help">{t("Keine offenen Aufträge für dich in diesem Workspace.")}</p>}
    <ul className="job-list">{jobs.map(job => {
      const percent = progress(job), active = isActive(job);
      return <li key={job.id} className={`job-card job-${job.status}`}>
        <div className="job-heading">
          {active ? <LoaderCircle size={18} className="spin" /> : job.status === "failed" ? <AlertCircle size={18} /> : <Check size={18} />}
          <strong title={job.filename}>{job.filename}</strong>
          {!active && (readOnly || !job.needs_review) && <button className="icon-button" aria-label={t("{0}: Auftrag ausblenden", { 0: job.filename })}
            onClick={() => void onDismiss(job.id).catch(e => setActionError(errorText(e)))}><X size={16} /></button>}
        </div>
        <small>{job.kind === "ocr" ? t("Texterkennung erneuern") : job.origin === "inbox" ? t("Aus Eingangsordner") : t("Manuell hochgeladen")}</small>
        <div className="job-status" role="status">{label(job, readOnly)}</div>
        {active && <progress aria-label={t("Fortschritt {0}", { 0: job.filename })} max={100} {...(percent === null ? {} : { value: percent })} />}
        {job.status === "uploading" && <small>{((job.loaded || 0) / 1048576).toFixed(1)} / {((job.total || 0) / 1048576).toFixed(1)} {t("MB übertragen")}</small>}
        {job.error && <p className="job-error" role="alert">{systemText(job.error)}</p>}
        {job.warning && <p className="job-warning">{systemText(job.warning)}</p>}
        {job.status === "done" && job.available && <button className="secondary" disabled={!!opening}
          onClick={async () => { setOpening(job.id); setActionError("");
            try { await onOpen(job); } catch (e) { setActionError(errorText(e)); } finally { setOpening(undefined); }
          }}><File size={16} />{job.needs_review && !readOnly ? t("Prüfen & erfassen") : t("Dokument öffnen")}</button>}
      </li>;
    })}</ul>
    <div className="modal-actions"><button className="secondary" onClick={onMinimize}><Minus size={17} />{t("Minimieren")}</button></div>
  </div>;
}
