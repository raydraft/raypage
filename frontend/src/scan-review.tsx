import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, LoaderCircle } from "lucide-react";
import { errorText, useWorkspaceApi } from "./api";

type ScanPage = { number: number; separator: boolean; blank_candidate: boolean; excluded: boolean; start: boolean; startOrigin?: number };
type Preview = { title: string; pages: Omit<ScanPage, "excluded" | "start">[] };
type Fields = { sender: string; designation: string; document_date: string };
type CaptureItem = Fields & { id: string; position: number; pages: number[]; saved: boolean; document_id: string | null };
type CaptureImport = { id: string; version_id: string; source_document_id: string; complete: boolean; source_trashed: boolean; items: CaptureItem[] };
type TitleSuggestion = { title: string | null; fields?: Fields; warning?: string | null };
type CaptureResult = { warnings: string[]; source_trashed: boolean };

function pageGroups(pages: ScanPage[]) {
  const groups: number[][] = [];
  let boundary = false;
  for (const p of pages) {
    if (p.start) boundary = true;
    if (p.excluded) continue;
    if (boundary || !groups.length) { groups.push([]); boundary = false; }
    groups[groups.length - 1].push(p.number);
  }
  return groups;
}

function moveBoundariesToKeptPages(pages: ScanPage[]) {
  let origin: number | undefined;
  return pages.map(p => {
    if (p.start) origin = p.startOrigin ?? p.number;
    if (p.excluded) return { ...p, start: false, startOrigin: undefined };
    const start = origin !== undefined, startOrigin = origin;
    origin = undefined;
    return { ...p, start, startOrigin };
  });
}

function updatePageExclusions(previous: ScanPage[], next: ScanPage[]) {
  // Restore only boundaries displaced by exclusion. An ordinary re-included
  // trailing page must stay in the previous document.
  const updated = next.map(p => ({ ...p }));
  for (let i = 0; i < next.length; i++) {
    if (!next[i].start) continue;
    const origin = next[i].startOrigin ?? next[i].number;
    let first = i;
    for (let j = origin - 1; j < i; j++) {
      if (previous[j].excluded && !next[j].excluded) { first = j; break; }
    }
    if (first < i) {
      updated[i].start = false;
      updated[i].startOrigin = undefined;
      updated[first].start = true;
      updated[first].startOrigin = origin;
    }
  }
  return moveBoundariesToKeptPages(updated);
}

function ItemCapture({ item, versionId, busy, last, ai, onAi, onSave }: {
  item: CaptureItem; versionId: string; busy: boolean; last: boolean; ai: boolean;
  onAi: (enabled: boolean) => void; onSave: (fields: Fields) => Promise<void>;
}) {
  const { api, fileUrl } = useWorkspaceApi();
  const [fields, setFields] = useState<Fields>({ sender: item.sender, designation: item.designation, document_date: item.document_date });
  const edited = useRef<Partial<Record<keyof Fields, boolean>>>({});
  const abortRef = useRef<AbortController | null>(null);
  const [retry, setRetry] = useState(0);
  const [suggesting, setSuggesting] = useState(false);
  const [warning, setWarning] = useState("");
  const [pageIndex, setPageIndex] = useState(0);
  useEffect(() => {
    if (!ai) { setSuggesting(false); return; }
    const abort = new AbortController(); abortRef.current = abort;
    setSuggesting(true); setWarning("");
    api<TitleSuggestion>(`/versions/${versionId}/title-suggestion`, {
      method: "POST", body: JSON.stringify({ pages: item.pages }), signal: abort.signal,
    }).then(result => {
      if (abort.signal.aborted) return;
      setWarning(result.warning || "");
      if (result.fields) setFields(old => ({
        sender: edited.current.sender ? old.sender : result.fields!.sender || "",
        designation: edited.current.designation ? old.designation : result.fields!.designation || "",
        document_date: edited.current.document_date ? old.document_date : result.fields!.document_date || "",
      }));
    }).catch(e => { if (!abort.signal.aborted) setWarning(errorText(e)); })
      .finally(() => { if (!abort.signal.aborted) setSuggesting(false); });
    return () => abort.abort();
  }, [ai, retry, item.id, versionId, api]);
  const edit = (key: keyof Fields, value: string) => {
    edited.current[key] = true; setFields(old => ({ ...old, [key]: value }));
  };
  const shownIndex = Math.min(pageIndex, item.pages.length - 1);
  const number = item.pages[shownIndex];
  return <div className="scan-layout scan-capture-layout">
    <div className="scan-large-preview">
      <div className="scan-pagination">
        <button className="icon-button" aria-label="Vorherige Dokumentseite" disabled={shownIndex === 0} onClick={() => setPageIndex(shownIndex - 1)}><ChevronLeft size={18} /></button>
        <span>Seite {shownIndex + 1} / {item.pages.length} · Originalseite {number}</span>
        <button className="icon-button" aria-label="Nächste Dokumentseite" disabled={shownIndex === item.pages.length - 1} onClick={() => setPageIndex(shownIndex + 1)}><ChevronRight size={18} /></button>
      </div>
      <a href={fileUrl(`/api/versions/${versionId}/file`) + `#page=${number}`} target="_blank" rel="noreferrer">
        <img src={fileUrl(`/api/versions/${versionId}/pages/${number}/image`)} alt={`Originalseite ${number}`} />
        <span>Im Original-PDF vergrößern ↗</span>
      </a>
    </div>
    <form className="capture-fields" onSubmit={e => { e.preventDefault(); abortRef.current?.abort(); setSuggesting(false); void onSave(fields); }}>
      <label>Datum / Zeitraum<input value={fields.document_date} maxLength={100} disabled={busy}
        placeholder="z. B. 2025 oder Januar bis März 2026" onChange={e => edit("document_date", e.target.value)} /></label>
      <label>Bezeichnung<input value={fields.designation} maxLength={200} required disabled={busy}
        placeholder="z. B. Rechnung" onChange={e => edit("designation", e.target.value)} /></label>
      <label>Absender<input value={fields.sender} maxLength={200} disabled={busy}
        placeholder="z. B. Stadtwerke" onChange={e => edit("sender", e.target.value)} /></label>
      <label className="scan-blank-toggle"><input type="checkbox" role="switch" checked={ai} disabled={busy}
        onChange={e => onAi(e.target.checked)} />KI-Angaben vorschlagen</label>
      <p>Nur Textauszüge dieses Dokuments werden an den eingerichteten Chatdienst gesendet. Prüfe die Angaben. Eigene Eingaben bleiben je Feld erhalten.</p>
      {suggesting && <p className="scan-title-status" role="status"><LoaderCircle className="spin" size={15} /> KI schlägt Angaben vor …</p>}
      {warning && <p role="status">{warning}</p>}
      {ai && warning && <button type="button" className="text-button" disabled={busy || suggesting}
        onClick={() => setRetry(n => n + 1)}>KI-Angaben erneut versuchen</button>}
      <button className="primary full" disabled={busy || !fields.designation.trim()} type="submit">
        {busy ? <><LoaderCircle className="spin" size={17} />Dokument wird gespeichert …</> : last ? "Dokument speichern" : "Speichern & weiter"}
      </button>
      <small>Dieses Dokument wird sofort gespeichert. Du kannst die Erfassung danach schließen und später fortsetzen.</small>
    </form>
  </div>;
}

export function ScanReview({ versionId, onBusy, onDone, onProgress }: {
  versionId: string; onBusy: (busy: boolean) => void;
  onDone: (result: CaptureResult) => Promise<void>; onProgress: () => Promise<void>;
}) {
  const { api, fileUrl } = useWorkspaceApi();
  const [pages, setPages] = useState<ScanPage[]>([]);
  const [capture, setCapture] = useState<CaptureImport | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [inspected, setInspected] = useState(1);
  const [confirmed, setConfirmed] = useState(false);
  const [ai, setAi] = useState(true);
  const [reviewPages, setReviewPages] = useState(false);
  const [planLocked, setPlanLocked] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    const load = async () => {
      try {
        const existing = await api<CaptureImport | null>(`/versions/${versionId}/scan-import`, { signal: abort.signal });
        if (abort.signal.aborted) return;
        if (existing) { setCapture(existing); return; }
        const result = await api<Preview>(`/versions/${versionId}/scan-preview`, { method: "POST", signal: abort.signal });
        if (abort.signal.aborted) return;
        setReviewPages(result.pages.some(p => p.separator) || result.pages.every(p => p.blank_candidate));
        let boundary = true;
        setPages(moveBoundariesToKeptPages(result.pages.map(p => {
          if (p.separator) { boundary = true; return { ...p, excluded: true, start: false }; }
          const start = boundary; boundary = false;
          return { ...p, excluded: p.blank_candidate, start };
        })));
      } catch (e) { if (!abort.signal.aborted) setError(errorText(e)); }
      finally { if (!abort.signal.aborted) setLoading(false); }
    };
    void load(); return () => abort.abort();
  }, [versionId, api]);
  const groups = pageGroups(pages).map(numbers => ({ pages: numbers }));
  const excluded = pages.filter(p => p.excluded).map(p => p.number);
  const blanks = pages.filter(p => p.blank_candidate);
  const excludeBlanks = blanks.every(p => p.excluded);
  const changePages = (next: ScanPage[]) => { setPages(next); setConfirmed(false); };
  const modify = (number: number, patch: Partial<ScanPage>) => {
    if (Object.hasOwn(patch, "start")) patch = { ...patch, startOrigin: patch.start ? number : undefined };
    changePages(updatePageExclusions(pages, pages.map(p => p.number === number ? { ...p, ...patch } : p)));
  };
  const refresh = async () => {
    try { await onProgress(); }
    catch { setError("Gespeichert. Die Dokumentliste konnte nicht aktualisiert werden. Bitte lade die App neu."); }
  };
  const start = async () => {
    setBusy(true); onBusy(true); setError("");
    try {
      const result = await api<CaptureImport>(`/versions/${versionId}/scan-import`, {
        method: "POST", body: JSON.stringify({ groups, excluded_pages: excluded }),
      });
      setCapture(result); await refresh();
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); onBusy(false); }
  };
  const single: CaptureItem = { id: `single-${versionId}`, position: 1,
    pages: pages.filter(p => !p.excluded).map(p => p.number), saved: false, document_id: null,
    sender: "", designation: "", document_date: "" };
  const current = capture ? capture.items.find(item => !item.saved) : !reviewPages && single.pages.length ? single : undefined;
  const save = async (fields: Fields) => {
    if (!current || busy) return;
    setBusy(true); onBusy(true); setError("");
    try {
      // Single documents go straight to classification. Lock their page plan only
      // when saving, so a missed separator can still be corrected beforehand.
      const active = capture || await api<CaptureImport>(`/versions/${versionId}/scan-import`, {
        method: "POST", body: JSON.stringify({ groups: [{ pages: single.pages }], excluded_pages: excluded }),
      });
      setPlanLocked(true);
      const item = active.items.find(item => !item.saved);
      if (!item) { await onDone({ warnings, source_trashed: active.source_trashed }); return; }
      const result = await api<{ import: CaptureImport; warnings: string[] }>(`/scan-imports/${active.id}/items/${item.id}`, {
        method: "POST", body: JSON.stringify(fields),
      });
      setCapture(result.import);
      const notices = [...warnings, ...result.warnings]; setWarnings(notices);
      await refresh();
      if (result.import.complete) {
        try { await onDone({ warnings: notices, source_trashed: result.import.source_trashed }); }
        catch { setError("Die Erfassung ist gespeichert. Bitte schließe die Vorschau und lade die App neu."); }
      }
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); onBusy(false); }
  };

  if (loading) return <p className="scan-loading" role="status"><LoaderCircle className="spin" size={18} /> Trennblätter und Dokumentseiten werden geprüft …</p>;
  return <div className="scan-review">
    <p className="capture-step">{capture ? "Angaben erfassen" : reviewPages ? "Schritt 1 von 2 · Seiten prüfen" : "Dokument klassifizieren"}</p>
    {error && <div role="alert" className="error-box">{error}</div>}
    {!capture && !reviewPages && !!pages.length && <>
      <p>Kein Trennblatt erkannt. Prüfe die KI-Vorschläge und speichere das Dokument.</p>
      <button className="text-button" disabled={busy || planLocked} onClick={() => setReviewPages(true)}>Scan manuell aufteilen / Seiten prüfen</button>
      {!!blanks.length && <div className="scan-summary">
        <label className="scan-blank-toggle"><input type="checkbox" role="switch" checked={excludeBlanks} disabled={busy || planLocked}
          onChange={e => changePages(updatePageExclusions(pages, pages.map(p => p.blank_candidate ? { ...p, excluded: e.target.checked } : p)))} />Leerseiten ausschließen</label>
        <p>{excluded.length} mögliche Leerseiten werden beim Speichern ausgeschlossen: {excluded.join(", ") || "keine"}.</p>
        <small>Unter „Seiten prüfen“ kannst du die erkannten Leerseiten ansehen. Das Original bleibt erhalten.</small>
      </div>}
    </>}
    {capture || !reviewPages ? <>
      <div className="capture-progress">
        <h3>{current ? `Dokument ${capture ? capture.items.indexOf(current) + 1 : 1} von ${capture?.items.length || 1}` : capture ? "Erfassung abgeschlossen" : "Keine Dokumentseiten verfügbar"}</h3>
        {capture && <p>{capture.items.filter(item => item.saved).length} von {capture.items.length} Dokumenten gespeichert</p>}
        {current && <small>Originalseiten: {current.pages.join(", ")}</small>}
      </div>
      {current ? <ItemCapture key={current.id} item={current} versionId={versionId} busy={busy}
        last={!capture || capture.items.filter(item => !item.saved).length === 1} ai={ai} onAi={setAi} onSave={save} /> : capture && <p role="status">Alle Dokumente sind gespeichert.</p>}
    </> : <>
      <p>Prüfe die Seiten und Dokumentgrenzen. Nur der QR-Code unserer Trennblätter gilt als Trenner.
        Mögliche Leerseiten sind zum Ausschließen vorgewählt. Du kannst sie wieder einschließen.
        Ein fehlender Text allein bedeutet nicht, dass die Seite leer ist. In diesem Schritt wird keine KI aufgerufen.</p>
      {!!pages.length && <>
      <div className="scan-summary">
        <strong>{pages.length} Seiten · {pages.filter(p => p.separator).length} Trennblätter · {pages.filter(p => p.blank_candidate).length} mögliche Leerseiten</strong>
        {!pages.some(p => p.separator) && <p>Kein Trennblatt erkannt. Setze „Neues Dokument ab hier“ an den gewünschten Stellen.</p>}
        <label className="scan-blank-toggle"><input type="checkbox" role="switch" checked={excludeBlanks}
          disabled={busy || !blanks.length}
          onChange={e => {
            const excluded = e.target.checked;
            changePages(updatePageExclusions(pages, pages.map(p => p.blank_candidate ? { ...p, excluded } : p)));
          }} />Leerseiten ausschließen</label>
        <small>Gilt für erkannte Leerseiten-Kandidaten. Einzelne Seiten kannst du unten separat ein- oder ausschließen.</small>
      </div>
      <div className="scan-layout">
        <div className="scan-large-preview">
          <div className="scan-pagination">
            <button className="icon-button" aria-label="Vorherige Scanseite" disabled={inspected <= 1} onClick={() => setInspected(inspected - 1)}><ChevronLeft size={18} /></button>
            <span>Originalseite {inspected} / {pages.length}</span>
            <button className="icon-button" aria-label="Nächste Scanseite" disabled={inspected >= pages.length} onClick={() => setInspected(inspected + 1)}><ChevronRight size={18} /></button>
          </div>
          <a href={fileUrl(`/api/versions/${versionId}/file`) + `#page=${inspected}`} target="_blank" rel="noreferrer" title="Seite im Original-PDF öffnen">
            <img src={fileUrl(`/api/versions/${versionId}/pages/${inspected}/image`)} alt={`Originalseite ${inspected}`} />
            <span>Im Original-PDF vergrößern ↗</span>
          </a>
        </div>
        <div className="scan-page-list">
          {pages.map(p => <div key={p.number} className={`scan-page-row ${p.excluded ? "excluded" : ""} ${p.number === inspected ? "inspected" : ""}`}>
            <button className="text-button" onClick={() => setInspected(p.number)}>Seite {p.number} ansehen</button>
            <small>{p.separator ? "Trennblatt erkannt" : p.blank_candidate ? "Diese Seite könnte leer sein. Bitte prüfen." : "Inhalt behalten"}</small>
            <label><input type="checkbox" checked={p.excluded} disabled={busy}
              onChange={e => modify(p.number, { excluded: e.target.checked })} />Seite {p.number} ausschließen</label>
            <label><input type="checkbox" checked={p.start} disabled={busy || p.excluded}
              onChange={e => modify(p.number, { start: e.target.checked })} />Neues Dokument ab Seite {p.number}</label>
          </div>)}
        </div>
      </div>
      <div className="scan-results">
        <h3>Ergebnis: {groups.length} Dokumente · {excluded.length} Seiten ausgeschlossen</h3>
        {groups.map((group, i) => <p className="scan-planned-group" key={group.pages[0]}>Dokument {i + 1} · Originalseiten: {group.pages.join(", ")}</p>)}
        {excluded.length > 0 && <p>Ausgeschlossen: {excluded.join(", ")}</p>}
        <p>Mit „Weiter zur Erfassung“ wird dieser Seitenplan gespeichert und festgelegt. Die Originale bleiben erhalten.
          Im nächsten Schritt erfasst und speicherst du jedes Dokument einzeln.
          Bei einer Aufteilung wandert der Originalscan erst nach dem letzten gespeicherten Dokument in den Papierkorb.</p>
        <label className="scan-confirm"><input type="checkbox" checked={confirmed} disabled={busy}
          onChange={e => setConfirmed(e.target.checked)} />Ich habe die Seiten geprüft und bestätige diese Aufteilung.</label>
        <button className="primary full" disabled={busy || !confirmed || !groups.length} onClick={start}>
          {busy ? <><LoaderCircle className="spin" size={17} />Seitenplan wird gespeichert …</> : "Weiter zur Erfassung"}
        </button>
      </div>
      </>}
    </>}
  </div>;
}
