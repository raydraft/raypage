import { ResetPassword } from "./account-security";
import { systemText, t, useLanguage } from "./i18n";
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import "./styles.css";

import { api, errorText, User } from "./api";
import { Invitation, WorkspaceShell } from "./workspaces";

import { Brand, Spinner } from "./ui";
import { Auth } from "./auth";
import { Workspace } from "./workspace";

function App() {
  useLanguage();
  const [inviteToken, setInviteToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("invite") || "");
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("reset") || "");
  const [initialWorkspace, setInitialWorkspace] = useState<string>();
  const clearInvite = () => {
    setInviteToken("");
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  };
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
  const refresh = () =>
    api<{ setup_required: boolean; user: User | null }>("/auth/status")
      .then(setState)
      .catch((e) => setError(errorText(e)));
  useEffect(() => {
    refresh();
    const handler = () => {
      setState((s) => (s ? { ...s, user: null } : null));
    };
    window.addEventListener("session-expired", handler);
    return () => window.removeEventListener("session-expired", handler);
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
  if (inviteToken) return <Invitation key={inviteToken} token={inviteToken} user={state.user}
    onCancel={clearInvite}
    onAccepted={(user, workspaceId) => {
      setInitialWorkspace(workspaceId); setState({ setup_required: false, user }); clearInvite();
    }}
    onLogout={async () => { await api("/auth/logout", { method: "POST" }); setState({ ...state, user: null }); }}
    login={<Auth setup={false} onSuccess={user => setState({ setup_required: false, user })} />}
  />;
  return state.user ? (
    <WorkspaceShell key={state.user.id} user={state.user} initialWorkspace={initialWorkspace}
      onLogout={() => { setInitialWorkspace(undefined); setState({ ...state, user: null }); }}>
      {(controls, workspace) => <Workspace key={workspace.id} user={state.user!} workspaceControls={controls}
        onLogout={() => { setInitialWorkspace(undefined); setState({ ...state, user: null }); }} />}
    </WorkspaceShell>
  ) : (
    <Auth
      setup={state.setup_required}
      onSuccess={(user) => setState({ setup_required: false, user })}
    />
  );
}
createRoot(document.getElementById("root")!).render(<App />);
