import { useEffect, useRef, useState } from "react";
import { api, errorText } from "./api";

export type InboxStatus = {
  setup_error?: string;
  choices: { id: string; label: string }[];
  binding: { source_id: string; enabled: boolean; authorized: boolean; last_checked?: string; error?: string; notice?: string } | null;
  recent: { filename: string; status: string; error?: string; sha256: string; can_retry?: boolean }[];
};

function selectedSource(state: InboxStatus, previous = "") {
  return [previous, state.binding?.source_id].find(id => state.choices.some(item => item.id === id))
    || state.choices[0]?.id || "";
}

export function useInboxStatus(workspaceId?: string) {
  const [state, setState] = useState<InboxStatus>();
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    setState(undefined); setError("");
    if (!workspaceId) return;
    const refresh = async () => {
      try {
        const result = await api<InboxStatus>(`/workspaces/${workspaceId}/inbox`);
        if (alive) { setState(result); setError(""); }
      } catch (e) { if (alive) setError(errorText(e)); }
      if (alive) timer = setTimeout(refresh, 5000);
    };
    void refresh();
    return () => { alive = false; clearTimeout(timer); };
  }, [workspaceId]);
  return { state, error };
}

export function InboxSummary({ state, error, onSettings }: {
  state?: InboxStatus; error: string; onSettings: () => void;
}) {
  const binding = state?.binding;
  const name = state?.choices.find(item => item.id === binding?.source_id)?.label || "Eingangsordner";
  return <section className="inbox-summary" aria-label="Status des Eingangsordners">
    <strong>{binding ? name : "Eingangsordner"}</strong>
    <p>{binding ? !binding.authorized ? "Freigabe prüfen" : binding.enabled ? "Automatische Übernahme aktiv" : "Übernahme pausiert"
      : state ? "Noch kein Ordner zugeordnet." : "Status wird geladen …"}
      {binding?.last_checked && <> · Zuletzt geprüft: {new Date(binding.last_checked).toLocaleString("de-DE")}</>}</p>
    {binding?.enabled && !binding.last_checked && <p>Wartet auf die erste Prüfung.</p>}
    {binding?.notice && <p role="status">{binding.notice}</p>}
    {(error || binding?.error) && <p className="error-box" role="alert">{error || binding?.error}</p>}
    {binding?.enabled && <p className="job-help">Der Ordner wird etwa alle 30 Sekunden geprüft, sobald die laufende Verarbeitung fertig ist.</p>}
    <button className="text-button" onClick={onSettings}>{binding ? "Ordnereinstellungen öffnen" : "Eingangsordner einrichten"}</button>
  </section>;
}

export function InboxSettings({ workspaceId }: { workspaceId: string }) {
  const [state, setState] = useState<InboxStatus>();
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [changing, setChanging] = useState(false);
  const generation = useRef(0);
  const base = `/workspaces/${workspaceId}/inbox`;
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      const sequence = generation.current;
      try {
        const result = await api<InboxStatus>(base);
        if (alive && sequence === generation.current) {
          setState(result); setError("");
          setSelected(old => selectedSource(result, old));
        }
      } catch (e) { if (alive && sequence === generation.current) setError(errorText(e)); }
      if (alive) timer = setTimeout(refresh, 5000);
    };
    void refresh();
    return () => { alive = false; clearTimeout(timer); };
  }, [base]);
  const update = async (enabled: boolean, remove = false) => {
    generation.current += 1;
    setBusy(true); setError("");
    try {
      await api(base, { method: remove ? "DELETE" : "PUT",
        ...(remove ? {} : { body: JSON.stringify({ source_id: selected, enabled }) }) });
      const result = await api<InboxStatus>(base);
      setState(result); setSelected(selectedSource(result)); setChanging(false);
    } catch (e) { setError(errorText(e)); }
    finally { generation.current += 1; setBusy(false); }
  };
  const labels: Record<string, string> = { queued: "Wartet", running: "Wird verarbeitet", review: "Bereit zum Prüfen", split: "Aufgeteilt und erfasst", done: "Erfasst", failed: "Fehlgeschlagen", known: "Bereits übernommen", unavailable: "Übernahme gespeichert, Archivkopie nicht verfügbar" };
  return <section className="workspace-section inbox-settings">
    <h3>Eingangsordner</h3>
    <p className="workspace-help">Raypage übernimmt PDF, JPEG und PNG als eigene Kopie. Die Dateien im Ordner bleiben unverändert.</p>
    {state && <>
      {state.setup_error && <p className="error-box" role="alert">{state.setup_error}</p>}
      {(!state.binding || changing) && (!!state.choices.length ? <form className="workspace-form" onSubmit={event => { event.preventDefault(); void update(true); }}>
        {state.choices.length > 1 ? <label>Freigegebener Eingangsordner<select value={selected} disabled={busy} onChange={event => setSelected(event.target.value)}>
          {!state.choices.some(item => item.id === selected) && <option value="">Bitte auswählen</option>}
          {state.choices.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select></label> : <p><strong>{state.choices[0].label}</strong></p>}
        <p className="workspace-help">Beim Aktivieren werden auch bereits vorhandene Dateien übernommen. Unterordner bleiben ausgeschlossen.</p>
        <button className="secondary" disabled={busy || !selected}>Ordner zuordnen und aktivieren</button>
        {changing && <button type="button" className="text-button" disabled={busy} onClick={() => {
          setChanging(false); setSelected(selectedSource(state));
        }}>Abbrechen</button>}
      </form> : <p className="workspace-help">Noch kein Ordner freigegeben. Binde ihn einmalig über die Docker-Konfiguration ein und weise ihn deinem Konto zu. Die Anleitung steht in docs/INBOX.md.</p>)}
      {state.binding && <div>
        <p><strong>{state.choices.find(item => item.id === state.binding?.source_id)?.label || "Eingangsordner"}</strong> ist diesem Workspace zugeordnet.</p>
        <p role="status">{state.binding.enabled ? "Automatische Übernahme aktiviert" : "Automatische Übernahme pausiert"}
          {state.binding.last_checked && <> · Zuletzt geprüft: {new Date(state.binding.last_checked).toLocaleString("de-DE")}</>}</p>
        {state.binding.notice && <p role="status">{state.binding.notice}</p>}
        {state.binding.error && <p className="error-box" role="alert">{state.binding.error}</p>}
        <div className="inbox-actions">
          {!changing && !!state.choices.length && <button className="text-button" disabled={busy} onClick={() => setChanging(true)}>Ordner wechseln</button>}
          {state.binding.enabled && <button className="secondary" disabled={busy || selected !== state.binding.source_id} onClick={() => update(false)}>Übernahme pausieren</button>}
          {!state.binding.enabled && state.binding.authorized && <button className="secondary" disabled={busy || selected !== state.binding.source_id} onClick={() => update(true)}>Übernahme fortsetzen</button>}
          <button className="text-button" disabled={busy} onClick={() => update(false, true)}>Zuordnung aufheben</button>
        </div>
      </div>}
      {state.binding && <p className="workspace-help">Scans prüfst du unter Eingang und Aufträge. Pausieren und Aufheben stoppen neue Übernahmen. Bereits gestartete Aufträge laufen weiter.</p>}
      {!!state.recent.length && <><h4>Letzte Übernahmen</h4><ul className="member-list">{state.recent.map((item, index) => <li key={index}>
        <div><strong>{item.filename}</strong><small>{labels[item.status] || item.status}{item.error && `: ${item.error}`}</small></div>
        {item.can_retry && state.binding?.authorized && <button className="text-button" disabled={busy} onClick={async () => {
          generation.current += 1; setBusy(true); setError("");
          try { setState(await api<InboxStatus>(base + "/retry", { method: "POST", body: JSON.stringify({ sha256: item.sha256 }) })); }
          catch (e) { setError(errorText(e)); }
          finally { generation.current += 1; setBusy(false); }
        }}>Erneut versuchen</button>}
      </li>)}</ul><p className="workspace-help">Raypage merkt sich übernommene Dateien. Wenn du die Archivkopie löschst, wird sie nicht automatisch wieder eingefügt. Du kannst sie aus dem Papierkorb wiederherstellen oder bewusst erneut hochladen.</p>
      <p className="workspace-help">Für einen erneuten Versuch nach einem Fehler muss die Datei noch im zugeordneten Ordner liegen und die Übernahme aktiviert sein.</p></>}
    </>}
    {error && <p className="error-box" role="alert">{error}</p>}
  </section>;
}
