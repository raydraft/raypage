import { locale, systemText, t } from "./i18n";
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
  const name = state?.choices.find(item => item.id === binding?.source_id)?.label || t("Eingangsordner");
  return <section className="inbox-summary" aria-label={t("Status des Eingangsordners")}>
    <strong>{binding ? name : t("Eingangsordner")}</strong>
    <p>{binding ? !binding.authorized ? t("Freigabe prüfen") : binding.enabled ? t("Automatische Übernahme aktiv") : t("Übernahme pausiert")
      : state ? t("Noch kein Ordner zugeordnet.") : t("Status wird geladen …")}
      {binding?.last_checked && <> {t("· Zuletzt geprüft:")} {new Date(binding.last_checked).toLocaleString(locale())}</>}</p>
    {binding?.enabled && !binding.last_checked && <p>{t("Wartet auf die erste Prüfung.")}</p>}
    {binding?.notice && <p role="status">{systemText(binding.notice)}</p>}
    {(error || binding?.error) && <p className="error-box" role="alert">{systemText(error || binding?.error)}</p>}
    {binding?.enabled && <p className="job-help">{t("Der Ordner wird etwa alle 30 Sekunden geprüft, sobald die laufende Verarbeitung fertig ist.")}</p>}
    <button className="text-button" onClick={onSettings}>{binding ? t("Ordnereinstellungen öffnen") : t("Eingangsordner einrichten")}</button>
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
  const labels: Record<string, string> = { queued: t("Wartet"), running: t("Wird verarbeitet"), review: t("Bereit zum Prüfen"), split: t("Aufgeteilt und erfasst"), done: t("Erfasst"), failed: t("Fehlgeschlagen"), known: t("Bereits übernommen"), unavailable: t("Übernahme gespeichert, Archivkopie nicht verfügbar") };
  return <section className="workspace-section inbox-settings">
    <h3>{t("Eingangsordner")}</h3>
    <p className="workspace-help inbox-intro">{t("PDF, JPEG und PNG automatisch übernehmen. Originale bleiben unverändert.")}</p>
    {!state && !error && <p className="workspace-help" role="status">{t("Status wird geladen …")}</p>}
    {state && <>
      {state.setup_error && <p className="error-box" role="alert">{systemText(state.setup_error)}</p>}
      {(!state.binding || changing) && (!!state.choices.length ? <form className="workspace-form" onSubmit={event => { event.preventDefault(); void update(true); }}>
        {state.choices.length > 1 ? <label>{t("Freigegebener Eingangsordner")}<select value={selected} disabled={busy} onChange={event => setSelected(event.target.value)}>
          {!state.choices.some(item => item.id === selected) && <option value="">{t("Bitte auswählen")}</option>}
          {state.choices.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select></label> : <p><strong>{state.choices[0].label}</strong></p>}
        <p className="workspace-help">{t("Beim Aktivieren werden auch bereits vorhandene Dateien übernommen. Unterordner bleiben ausgeschlossen.")}</p>
        <button className="secondary" disabled={busy || !selected}>{t("Ordner zuordnen und aktivieren")}</button>
        {changing && <button type="button" className="text-button" disabled={busy} onClick={() => {
          setChanging(false); setSelected(selectedSource(state));
        }}>{t("Abbrechen")}</button>}
      </form> : <p className="workspace-help">{t("Noch kein Ordner freigegeben. Binde ihn einmalig über die Docker-Konfiguration ein und weise ihn deinem Konto zu. Die Anleitung steht in docs/INBOX.md.")}</p>)}
      {state.binding && <div className="inbox-binding">
        <div className="inbox-binding-heading">
          <strong>{state.choices.find(item => item.id === state.binding?.source_id)?.label || t("Eingangsordner")}</strong>
          <span className={`inbox-state ${!state.binding.authorized ? "inbox-state-warning" : state.binding.enabled ? "inbox-state-active" : ""}`} role="status">
            {!state.binding.authorized ? t("Freigabe prüfen") : state.binding.enabled ? t("Aktiv") : t("Pausiert")}
          </span>
        </div>
        <p className="inbox-last-check">{state.binding.last_checked ? <>
          <span>{t("Zuletzt geprüft")}</span>
          <time dateTime={state.binding.last_checked} title={new Date(state.binding.last_checked).toLocaleString(locale())}>
            {new Date(state.binding.last_checked).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" })}
          </time>
        </> : t("Wartet auf die erste Prüfung.")}</p>
        {state.binding.notice && <p role="status">{systemText(state.binding.notice)}</p>}
        {state.binding.error && <p className="error-box" role="alert">{systemText(state.binding.error)}</p>}
        <div className="inbox-actions">
          {state.binding.enabled && <button className="secondary" disabled={busy || selected !== state.binding.source_id} onClick={() => update(false)}>{t("Übernahme pausieren")}</button>}
          {!state.binding.enabled && state.binding.authorized && <button className="secondary" disabled={busy || selected !== state.binding.source_id} onClick={() => update(true)}>{t("Übernahme fortsetzen")}</button>}
          {!changing && !!state.choices.length && <button className="text-button" disabled={busy} onClick={() => setChanging(true)}>{t("Ordner wechseln")}</button>}
          <button className="text-button" disabled={busy} onClick={() => update(false, true)}>{t("Zuordnung aufheben")}</button>
        </div>
      </div>}
      {state.binding && <p className="workspace-help inbox-review-hint">{t("Scans prüfst du unter Eingang und Aufträge.")}</p>}
      {!!state.recent.length && <><h4>{t("Letzte Übernahmen")}</h4><ul className="member-list">{state.recent.map((item, index) => <li key={index}>
        <div><strong>{item.filename}</strong><small>{labels[item.status] || item.status}{item.error && `: ${systemText(item.error)}`}</small></div>
        {item.can_retry && state.binding?.authorized && <button className="text-button" disabled={busy} onClick={async () => {
          generation.current += 1; setBusy(true); setError("");
          try { setState(await api<InboxStatus>(base + "/retry", { method: "POST", body: JSON.stringify({ sha256: item.sha256 }) })); }
          catch (e) { setError(errorText(e)); }
          finally { generation.current += 1; setBusy(false); }
        }}>{t("Erneut versuchen")}</button>}
      </li>)}</ul></>}
    </>}
    {error && <p className="error-box" role="alert">{systemText(error)}</p>}
    <details className="workspace-details inbox-explanation"><summary>{t("Hinweise zum Import")}</summary>
      <p className="workspace-help">{t("Raypage übernimmt PDF, JPEG und PNG als eigene Kopie. Die Dateien im Ordner bleiben unverändert.")}</p>
      <p className="workspace-help">{t("Pausieren und Aufheben stoppen neue Übernahmen. Bereits gestartete Aufträge laufen weiter.")}</p>
      <p className="workspace-help">{t("Raypage merkt sich übernommene Dateien. Wenn du die Archivkopie löschst, wird sie nicht automatisch wieder eingefügt. Du kannst sie aus dem Papierkorb wiederherstellen oder bewusst erneut hochladen.")}</p>
      <p className="workspace-help">{t("Für einen erneuten Versuch nach einem Fehler muss die Datei noch im zugeordneten Ordner liegen und die Übernahme aktiviert sein.")}</p>
    </details>
  </section>;
}
