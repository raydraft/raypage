import { useEffect, useId, useRef, useState } from "react";
import { LogOut, UserRound } from "lucide-react";
import { api, errorText, User } from "./api";
import { Language, systemText, t, useLanguage } from "./i18n";
import { AccountSecurity } from "./account-security";
import { MFASettings } from "./mfa";
import { Administration } from "./administration";
import { Updates, UpdateStatus } from "./updates";
import { Modal, Spinner } from "./ui";

export function LanguageSelect() {
  const [language, setLanguage] = useLanguage();
  return <label className="language-select">
    <span>{t("Sprache")}</span>
    <select aria-label={t("Sprache")} value={language} onChange={event => setLanguage(event.target.value as Language)}>
      <option value="de" lang="de">Deutsch</option>
      <option value="en" lang="en">English</option>
    </select>
  </label>;
}

export function LogoutConfirmation({ onLogout, onClose }: {
  onLogout: () => Promise<void>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const cancelButton = useRef<HTMLButtonElement>(null);
  useEffect(() => { cancelButton.current?.focus(); }, []);
  const confirm = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError("");
    try { await onLogout(); onClose(); }
    catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Modal title={t("Abmelden?")} onClose={() => { if (!inFlight.current) onClose(); }}>
    <p>{t("Nicht gespeicherte Eingaben und temporäre Chats gehen beim Abmelden verloren.")}</p>
    <p className="workspace-help">{t("Laufende Übertragungen werden abgebrochen. Bereits übertragene Dateien werden im Hintergrund weiterverarbeitet.")}</p>
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    <div className="confirmation-actions">
      <button ref={cancelButton} className="secondary" disabled={busy} onClick={onClose}>{t("Abbrechen")}</button>
      <button className="primary" disabled={busy} onClick={() => void confirm()}>
        {busy ? <Spinner /> : <LogOut size={16} />}{t("Abmelden")}
      </button>
    </div>
  </Modal>;
}

export function AccountMenu({ user, onLogout, onAudit }: { user: User; onLogout: () => void; onAudit?: () => void }) {
  const [open, setOpen] = useState(false);
  const [operator, setOperator] = useState(false);
  const [operatorMissing, setOperatorMissing] = useState(false);
  const [operatorHelp, setOperatorHelp] = useState(false);
  const [administration, setAdministration] = useState(false);
  const [updates, setUpdates] = useState(false);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus | null>(null);
  const [updateError, setUpdateError] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const updateRequest = useRef<AbortController | null>(null);
  const checkUpdates = (force = false) => {
    if (force && (updateRequest.current || cooldown > 0)) return;
    updateRequest.current?.abort();
    const controller = new AbortController();
    updateRequest.current = controller;
    setCheckingUpdates(true); setUpdateError(false);
    api<UpdateStatus>(force ? "/admin/updates/check" : "/admin/updates", {
      signal: controller.signal, ...(force ? { method: "POST" } : {}),
    }).then(result => {
      if (!controller.signal.aborted) { setUpdateStatus(result); setCooldown(result.retry_after || 0); }
    }).catch(() => { if (!controller.signal.aborted) setUpdateError(true); })
      .finally(() => { if (!controller.signal.aborted) { updateRequest.current = null; setCheckingUpdates(false); } });
  };
  useEffect(() => {
    updateRequest.current?.abort();
    updateRequest.current = null;
    setUpdateStatus(null); setUpdateError(false); setCheckingUpdates(false); setCooldown(0);
    if (!operator) return;
    checkUpdates();
    return () => updateRequest.current?.abort();
  }, [operator, user.id]);
  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setTimeout(() => setCooldown(value => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [cooldown]);
  useEffect(() => {
    let active = true;
    setOperator(false); setOperatorMissing(false); setOperatorHelp(false);
    api<{ is_operator: boolean; operator_setup_required?: boolean }>("/admin/status").then(result => {
      if (active) { setOperator(result.is_operator); setOperatorMissing(result.operator_setup_required === true); }
    }).catch(() => { if (active) { setOperator(false); setOperatorMissing(false); } });
    return () => { active = false; };
  }, [user.id]);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [security, setSecurity] = useState<"password" | "sessions" | null>(null);
  const [mfa, setMfa] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector("select")?.focus();
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault(); setOpen(false); trigger.current?.focus();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  const closeConfirmation = () => {
    setConfirmLogout(false);
    requestAnimationFrame(() => trigger.current?.focus());
  };
  return <div className="account-menu" ref={wrapper} onBlur={event => {
    if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    {operatorMissing && <button className="secondary operator-setup-trigger" onClick={() => setOperatorHelp(true)}>{t("Betreiber fehlt")}</button>}
    <button ref={trigger} className="avatar" title={user.email}
      aria-label={t("Benutzermenü")} aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => setOpen(value => !value)}>
      <span>{user.email[0].toUpperCase()}</span><UserRound size={17} />
    </button>
    {open && <div ref={menu} id={id} role="dialog" aria-label={t("Benutzerkonto")} className="account-popover">
      <strong className="account-email">{user.email}</strong>
      <LanguageSelect />
      {onAudit && <button className="account-logout" onClick={() => { setOpen(false); onAudit(); }}>{t("Workspace-Audit-Log")}</button>}
      {operator && <button className="account-logout" onClick={() => { setOpen(false); setAdministration(true); }}>{t("Konten verwalten")}</button>}
      {operator && <button className="account-logout" onClick={() => { setOpen(false); setUpdates(true); }}>
        {updateStatus?.status === "available" ? t("Update verfügbar") : t("Updates")}</button>}
      <button className="account-logout" onClick={() => { setOpen(false); setSecurity("password"); }}>{t("Passwort ändern")}</button>
      <button className="account-logout" onClick={() => { setOpen(false); setMfa(true); }}>{t("Zwei-Faktor-Authentifizierung")}</button>
      <button className="account-logout" onClick={() => { setOpen(false); setSecurity("sessions"); }}>{t("Andere Sitzungen abmelden")}</button>
      <button className="account-logout" onClick={() => { setOpen(false); setConfirmLogout(true); }}>
        <LogOut size={16} />{t("Abmelden")}
      </button>
    </div>}
    {security && <AccountSecurity mode={security} onClose={() => {
      setSecurity(null); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {mfa && <MFASettings onClose={() => { setMfa(false); requestAnimationFrame(() => trigger.current?.focus()); }} />}
    {administration && <Administration userId={user.id} onClose={() => {
      setAdministration(false); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {updates && <Updates status={updateStatus} error={updateError} checking={checkingUpdates} cooldown={cooldown}
      onCheck={() => checkUpdates(true)} onClose={() => {
      setUpdates(false); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {operatorHelp && <Modal title={t("Betreiber einrichten")} onClose={() => setOperatorHelp(false)}>
      <p>{t("Für diese Instanz wurde noch kein aktiver Betreiber eingerichtet.")}</p>
      <p>{t("Deshalb sind Kontenverwaltung und Update-Hinweise noch nicht verfügbar. Die Person mit Serverzugriff muss einem bestehenden Konto die Betreiberrolle zuweisen. Danach ist eine neue Anmeldung nötig.")}</p>
      <a href="https://github.com/raydraft/raypage/blob/main/docs/OPERATIONS.md#account-administration" target="_blank" rel="noopener noreferrer">{t("Anleitung zur Betreiber-Einrichtung")}</a>
    </Modal>}
    {confirmLogout && <LogoutConfirmation onClose={closeConfirmation} onLogout={async () => {
      await api("/auth/logout", { method: "POST" });
      onLogout();
    }} />}
  </div>;
}
