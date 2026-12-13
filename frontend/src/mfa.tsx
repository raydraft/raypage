import { FormEvent, useEffect, useRef, useState } from "react";
import { api, errorText } from "./api";
import { systemText, t } from "./i18n";
import { Modal, Spinner } from "./ui";

type Status = { required?: boolean; enabled: boolean; recovery_codes_remaining: number };
type Setup = { setup_id: string; secret: string; qr_image: string; expires_at: string };

export function MFASettings({ onClose }: { onClose: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [action, setAction] = useState<"disable" | "codes" | null>(null);
  const [disabledComplete, setDisabledComplete] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const codeInput = useRef<HTMLInputElement>(null);
  const codesHeading = useRef<HTMLHeadingElement>(null);
  const doneButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    api<Status>("/auth/mfa", { signal: controller.signal }).then(setStatus)
      .catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => controller.abort();
  }, []);
  useEffect(() => { if (setup) codeInput.current?.focus(); }, [setup]);
  useEffect(() => { if (codes) codesHeading.current?.focus(); }, [codes]);
  useEffect(() => { if (disabledComplete) doneButton.current?.focus(); }, [disabledComplete]);
  const close = () => {
    if (inFlight.current) return;
    if (setup) void api("/auth/mfa/setup/cancel", { method: "POST", body: JSON.stringify({ setup_id: setup.setup_id }) }).catch(() => {});
    onClose();
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current || !status) return;
    inFlight.current = true; setBusy(true); setError("");
    try {
      const body = { current_password: password, code };
      if (setup) {
        const result = await api<{ recovery_codes: string[] }>("/auth/mfa/enable", {
          method: "POST", body: JSON.stringify({ ...body, setup_id: setup.setup_id }),
        });
        setSetup(null); setCodes(result.recovery_codes); setStatus({ enabled: true, recovery_codes_remaining: result.recovery_codes.length });
      } else if (status.enabled && action) {
        const result = await api<{ recovery_codes?: string[] }>(`/auth/mfa/${action === "disable" ? "disable" : "recovery-codes"}`, {
          method: "POST", body: JSON.stringify(body),
        });
        setCodes(result.recovery_codes || null);
        setStatus({ enabled: action !== "disable", recovery_codes_remaining: result.recovery_codes?.length || 0 });
        setDisabledComplete(action === "disable");
        setAction(null);
      } else {
        setSetup(await api<Setup>("/auth/mfa/setup", { method: "POST", body: JSON.stringify({ current_password: password }) }));
        return;
      }
      setPassword(""); setCode("");
    } catch (e) {
      const message = errorText(e);
      if (message === 'Die MFA-Einrichtung ist abgelaufen. Bitte starte sie erneut.') { setSetup(null); setCode(""); }
      setError(message);
    }
    finally { inFlight.current = false; setBusy(false); }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob(["Raypage\n\n" + codes!.join("\n") + "\n"], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement('a'); link.href = url; link.download = 'raypage-recovery-codes.txt'; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const title = t("Zwei-Faktor-Authentifizierung");
  return <Modal title={title} onClose={close}>
    <div className="mfa-settings">
      {error && <div className="error-box" role="alert">{systemText(error)}</div>}
      {!status && !error && <p role="status"><Spinner /> {t("Wird geladen …")}</p>}
      {disabledComplete ? <>
        <p role="status">{t("Zwei-Faktor-Authentifizierung wurde deaktiviert.")}</p>
        <div className="confirmation-actions">
          <button ref={doneButton} className="primary" onClick={close}>{t("Schließen")}</button>
        </div>
      </> : codes ? <>
        <h3 ref={codesHeading} tabIndex={-1}>{t("Wiederherstellungscodes sichern")}</h3>
        <p>{t("Diese Codes werden nur jetzt angezeigt. Jeder Code funktioniert einmal anstelle der Authenticator-App. Bewahre sie sicher und getrennt von deinem Gerät auf.")}</p>
        <ul className="mfa-recovery-codes">{codes.map(value => <li key={value}><code>{value}</code></li>)}</ul>
        <div className="confirmation-actions">
          <button className="secondary" onClick={download}>{t("Codes herunterladen")}</button>
          <button className="primary" onClick={close}>{t("Codes gesichert — schließen")}</button>
        </div>
      </> : status && <>
        <p role="status">{status.enabled ? t("Zwei-Faktor-Authentifizierung ist aktiviert.") : t("Zwei-Faktor-Authentifizierung ist noch nicht aktiviert.")}</p>
        {status.enabled && !action ? <>
          <p>{t("{0} Wiederherstellungscodes verbleiben.", { 0: status.recovery_codes_remaining })}</p>
          {status.required && <p>{t("Ein Workspace erfordert Zwei-Faktor-Authentifizierung.")}</p>}
          <div className="confirmation-actions">
            <button className="secondary" onClick={() => setAction("codes")}>{t("Neue Wiederherstellungscodes")}</button>
            {!status.required && <button className="secondary" onClick={() => setAction("disable")}>{t("MFA deaktivieren")}</button>}
          </div>
        </> : <>
          {setup ? <>
            <p>{t("Scanne den QR-Code mit deiner Authenticator-App oder trage den Einrichtungsschlüssel manuell ein. Bestätige anschließend mit einem aktuellen sechsstelligen Code. Die Einrichtung gilt zehn Minuten.")}</p>
            <img className="mfa-qr" src={setup.qr_image} alt={t("QR-Code für die Authenticator-App")} />
            <label>{t("Einrichtungsschlüssel")}<input className="mfa-secret" readOnly value={setup.secret} autoComplete="off" /></label>
          </> : <p>{action === "disable" ? t("Bestätige die Deaktivierung mit deinem Passwort und einem Authenticator- oder Wiederherstellungscode. Alle anderen Sitzungen werden abgemeldet.")
            : action === "codes" ? t("Neue Codes ersetzen alle bisherigen Wiederherstellungscodes. Bestätige mit Passwort und zweitem Faktor.")
            : status.required ? t("Bitte richte zuerst die Zwei-Faktor-Authentifizierung ein.")
            : t("Schütze dein Konto zusätzlich mit einer Authenticator-App. MFA ist freiwillig. Bei der Aktivierung werden alle anderen Sitzungen abgemeldet.")}</p>}
          <form className="account-security-form" onSubmit={submit}>
            <label>{t("Aktuelles Passwort")}<input type="password" autoComplete="current-password" maxLength={256} required
              value={password} onChange={event => setPassword(event.target.value)} autoFocus /></label>
            {(setup || action) && <label>{setup ? t("Authenticator-Code") : t("Sicherheitscode oder Wiederherstellungscode")}<input ref={codeInput}
              type="text" inputMode={setup ? "numeric" : "text"} autoComplete="one-time-code" required maxLength={setup ? 6 : 100}
              pattern={setup ? '[0-9]{6}' : undefined} value={code} onChange={event => setCode(event.target.value)} /></label>}
            <div className="confirmation-actions">
              <button type="button" className="secondary" disabled={busy} onClick={close}>{t("Abbrechen")}</button>
              <button className="primary" disabled={busy}>{busy && <Spinner />}{setup ? t("MFA aktivieren")
                : action === "disable" ? t("MFA deaktivieren") : action === "codes" ? t("Codes erneuern") : t("Authenticator einrichten")}</button>
            </div>
          </form>
        </>}
      </>}
    </div>
  </Modal>;
}
