import { useEffect, useRef, useState } from "react";
import { ClipboardList, Download, Users, ShieldCheck, Gauge } from "lucide-react";
import { api, errorText, WorkspaceInfo } from "./api";
import { Administration, AuditLog } from "./administration";
import { systemText, t } from "./i18n";
import { Updates, UpdateStatus } from "./updates";
import { Spinner } from "./ui";

import { RolesSettings } from "./roles";
import { TokenBudgetSettings } from "./token-budget";

type Section = "accounts" | "audit" | "updates" | "roles" | "budgets";
function currentSection(): Section {
  const value = window.location.hash.split("/")[1];
  return value === "roles" || value === "audit" || value === "updates" || value === "budgets" ? value : "accounts";
}

function UpdateSettings() {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [error, setError] = useState(false);
  const [checking, setChecking] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const check = (force = false) => {
    if (pending.current || (force && cooldown > 0)) return;
    const controller = new AbortController(); pending.current = controller;
    setChecking(true); setError(false);
    api<UpdateStatus>(force ? "/admin/updates/check" : "/admin/updates", {
      signal: controller.signal, ...(force ? { method: "POST" } : {}),
    }).then(value => {
      if (!controller.signal.aborted) { setStatus(value); setCooldown(value.retry_after || 0); }
    }).catch(() => { if (!controller.signal.aborted) setError(true); })
      .finally(() => { if (!controller.signal.aborted) { pending.current = null; setChecking(false); } });
  };
  useEffect(() => { check(); return () => { pending.current?.abort(); pending.current = null; }; }, []);
  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setTimeout(() => setCooldown(value => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [cooldown]);
  return <Updates status={status} error={error} checking={checking} cooldown={cooldown} onCheck={() => check(true)} />;
}

export function SettingsPage({ userId, onClose, workspaces, onChanged }: { userId: string; onClose: () => void; workspaces: WorkspaceInfo[]; onChanged: () => Promise<void> }) {
  const [section, setSection] = useState<Section>(currentSection);
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    setError(""); setAllowed(null);
    const controller = new AbortController();
    api<{ is_operator: boolean }>("/admin/status", { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setAllowed(value.is_operator);
    }).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    title.current?.focus();
    return () => controller.abort();
  }, [userId, retry]);
  useEffect(() => {
    const changed = () => setSection(currentSection());
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  const sections = [
    { id: "accounts" as const, label: t("Konten verwalten"), icon: Users },
    { id: "roles" as const, label: t("Rollen und Rechte"), icon: ShieldCheck },
    { id: "budgets" as const, label: t("Verbrauch & Budgets"), icon: Gauge },
    { id: "audit" as const, label: t("Verwaltungsprotokoll"), icon: ClipboardList },
    { id: "updates" as const, label: t("Updates"), icon: Download },
  ];
  return <main className="settings-page" aria-labelledby="settings-title">
    <div className="settings-heading">
      <div><h1 ref={title} tabIndex={-1} id="settings-title">{t("Einstellungen")}</h1>
        <p>{t("Verwaltung dieser Raypage-Instanz")}</p></div>
      <button className="secondary" onClick={onClose}>{t("Zurück zum Archiv")}</button>
    </div>
    {error ? <div className="error-box" role="alert">{systemText(error)} <button className="secondary" onClick={() => setRetry(value => value + 1)}>{t("Erneut versuchen")}</button></div>
      : allowed === null ? <p role="status"><Spinner /> {t("Wird geladen …")}</p>
      : !allowed ? <p role="status">{t("Diese Einstellungen sind nur für Betreiber zugänglich.")}</p>
      : <div className="settings-layout">
        <nav className="settings-nav" aria-label={t("Einstellungsbereiche")}>
          {sections.map(item => <button key={item.id} aria-current={section === item.id ? "page" : undefined}
            onClick={() => { setSection(item.id); window.location.hash = `settings/${item.id}`; }}>
            <item.icon size={18} /><span>{item.label}</span>
          </button>)}
        </nav>
        <div className="settings-content">
          {section === "accounts" ? <Administration userId={userId} />
            : section === "roles" ? <RolesSettings userId={userId} workspaces={workspaces} onChanged={onChanged} />
            : section === "budgets" ? <TokenBudgetSettings onChanged={onChanged} />
            : section === "audit" ? <section className="settings-panel" aria-label={t("Verwaltungsprotokoll")}>
              <h2>{t("Verwaltungsprotokoll")}</h2><AuditLog showTitle={false} />
            </section> : <UpdateSettings />}
        </div>
      </div>}
  </main>;
}
