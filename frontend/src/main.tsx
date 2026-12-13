import { MFASettings } from "./mfa";
import { ResetPassword } from "./account-security";
import { systemText, t, useLanguage } from "./i18n";
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import "./styles.css";

import { api, errorText, User, waitForSessionChanges, getSessionRevision } from "./api";
import { Invitation, WorkspaceShell } from "./workspaces";

import { Brand, Spinner } from "./ui";
import { Auth } from "./auth";
import { Workspace } from "./workspace";

function App() {
  useLanguage();
  const [inviteToken, setInviteToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("invite") || "");
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("reset") || "");
  const [setupOpen, setSetupOpen] = useState(true);
  const [initialWorkspace, setInitialWorkspace] = useState<string>();
  const clearInvite = () => {
    setInviteToken("");
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  };
  useEffect(() => {
    const home = () => {
      setInviteToken(""); setResetToken("");
      window.location.hash = "";
    };
    window.addEventListener("raypage-home", home);
    return () => window.removeEventListener("raypage-home", home);
  }, []);
  useEffect(() => {
    const change = () => {
      const params = new URLSearchParams(window.location.hash.slice(1));
      setInviteToken(params.get("invite") || "");
      if (params.get("reset")) {
        setResetToken(params.get("reset")!);
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
    };
    change();
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const [state, setState] = useState<{
      setup_required: boolean;
      user: User | null;
    } | null>(null),
    [error, setError] = useState("");
  const clearWorkspaceState = () => {
    if (window.location.hash === "#audit" || window.location.hash.startsWith("#settings")) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setInitialWorkspace(undefined);
  };
  const logout = () => {
    clearWorkspaceState();
    setState(current => current ? { ...current, user: null } : null);
  };
  const refresh = () =>
    api<{ setup_required: boolean; user: User | null }>("/auth/status")
      .then(current => { if (!current.user) clearWorkspaceState(); setState(current); })
      .catch((e) => setError(errorText(e)));
  useEffect(() => {
    refresh();
    let active = true;
    let checking = false;
    let requested = 0;
    const handler = async () => {
      requested++;
      if (checking) return;
      checking = true;
      try {
        while (active) {
          await waitForSessionChanges();
          const revision = getSessionRevision();
          const requestNumber = requested;
          try {
            const current = await api<{ setup_required: boolean; user: User | null }>("/auth/status");
            if (revision !== getSessionRevision() || requestNumber !== requested) continue;
            if (active) {
              if (!current.user) clearWorkspaceState();
              setState(current);
            }
            break;
          } catch (e) {
            if (revision !== getSessionRevision() || requestNumber !== requested) continue;
            throw e;
          }
        }
      } catch {
        if (active) logout();
      } finally { checking = false; }
    };
    window.addEventListener("session-expired", handler);
    return () => { active = false; window.removeEventListener("session-expired", handler); };
  }, []);
  if (!state)
    return (
      <div className="boot">
        <Brand />
        {error ? (
          <>
            <p role="alert">{systemText(error)}</p>
            <button
              className="secondary"
              onClick={() => {
                setError("");
                refresh();
              }}
            > {t("Erneut versuchen")} </button>
          </>
        ) : (
          <Spinner />
        )}
      </div>
    );
  if (resetToken) return <ResetPassword key={resetToken} token={resetToken} onDone={() => {
    setResetToken(""); setState(null); void refresh();
  }} />;
  if (state.user?.mfa_setup_required) return <main className="invite-page"><section className="auth-card">
    <h1>{t("Zwei-Faktor-Authentifizierung erforderlich")}</h1>
    <p>{t("Bitte richte zuerst die Zwei-Faktor-Authentifizierung ein.")}</p>
    <button className="primary full" onClick={() => setSetupOpen(true)}>{t("Authenticator einrichten")}</button>
    <button className="secondary full" onClick={async () => { await api("/auth/logout", { method: "POST" }); logout(); }}>{t("Abmelden")}</button>
    {setupOpen && <MFASettings onClose={() => { setSetupOpen(false); void refresh(); }} />}
  </section></main>;
  if (inviteToken) return <Invitation key={inviteToken} token={inviteToken} user={state.user}
    onCancel={clearInvite}
    onAccepted={(user, workspaceId) => {
      setInitialWorkspace(workspaceId); setState({ setup_required: false, user }); clearInvite();
    }}
    onLogout={async () => { await api("/auth/logout", { method: "POST" }); logout(); }}
    login={<Auth setup={false} onSuccess={user => setState({ setup_required: false, user })} />}
  />;
  return state.user ? (
    <WorkspaceShell key={state.user.id} user={state.user} initialWorkspace={initialWorkspace}
      onLogout={logout}>
      {(controls, workspace, auditOpen, onAuditChange, auditRevision, settingsOpen) => <Workspace key={workspace.id} user={state.user!} workspaceControls={controls}
        auditOpen={auditOpen} settingsOpen={settingsOpen} onAuditChange={onAuditChange} auditRevision={auditRevision}
        onLogout={logout} />}
    </WorkspaceShell>
  ) : (
    <Auth
      setup={state.setup_required}
      onSuccess={(user) => setState({ setup_required: false, user })}
    />
  );
}
createRoot(document.getElementById("root")!).render(<App />);
