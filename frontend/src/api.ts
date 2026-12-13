import { createContext, useContext, useMemo } from "react";

export type User = { mfa_setup_required?: boolean; id: string; email: string };
export type WorkspaceInfo = {
  id: string; name: string; role: "owner" | "member" | "viewer";
  member_count: number; created_at: string;
};
export const WorkspaceContext = createContext<WorkspaceInfo | null>(null);

const sessionChanges = new Set<Promise<void>>();
export class ApiError extends Error {
  constructor(message: string, public readonly status: number) { super(message); }
}
let sessionRevision = 0;
export const getSessionRevision = () => sessionRevision;
export async function waitForSessionChanges() {
  while (sessionChanges.size) await Promise.all([...sessionChanges]);
}

export async function api<T>(url: string, options: RequestInit = {}): Promise<T> {
  // A stale request may return 401 while a password change is setting a new
  // cookie. Let the app validate that cookie after session-changing calls settle.
  let settle: (() => void) | undefined;
  const sessionChange = options.method === "POST" && ["/auth/password", "/auth/login", "/auth/setup", "/auth/logout", "/invites/accept", "/auth/mfa/enable", "/auth/mfa/disable"].includes(url)
    ? new Promise<void>(resolve => { settle = resolve; }) : null;
  if (sessionChange) { sessionChanges.add(sessionChange); sessionRevision++; }
  try {
    const headers = new Headers(options.headers);
    if (options.body && !(options.body instanceof FormData))
      headers.set("Content-Type", "application/json");
    const res = await fetch("/api" + url, { ...options, headers, credentials: "same-origin" });
    if (!res.ok) {
      let detail = `Die Anfrage ist fehlgeschlagen (${res.status}).`;
      try {
        const payload = await res.json();
        if (typeof payload.detail === "string") detail = payload.detail;
      } catch { /* non-JSON */ }
      if (res.status === 401 && !url.startsWith("/auth/"))
        window.dispatchEvent(new Event("session-expired"));
      throw new ApiError(detail, res.status);
    }
    return res.status === 204 ? undefined as T : await res.json();
  } finally {
    if (sessionChange) { sessionChanges.delete(sessionChange); sessionRevision++; settle!(); }
  }
}

// Capture the workspace per mounted view. In-flight requests from an old view
// cannot change their scope when another tab or view switches workspaces.
export function useWorkspaceApi() {
  const workspace = useContext(WorkspaceContext);
  if (!workspace) throw new Error("Workspace fehlt.");
  return useMemo(() => ({
    api: <T,>(url: string, options: RequestInit = {}) => {
      const headers = new Headers(options.headers);
      headers.set("X-Workspace-ID", workspace.id);
      return api<T>(url, { ...options, headers });
    },
    upload: <T,>(form: FormData, onProgress: (loaded: number, total: number) => void, signal: AbortSignal) =>
      new Promise<T>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const abort = () => xhr.abort();
        xhr.open("POST", "/api/upload-jobs");
        xhr.setRequestHeader("X-Workspace-ID", workspace.id);
        xhr.responseType = "json";
        xhr.upload.onprogress = event => {
          if (event.lengthComputable) onProgress(event.loaded, event.total);
        };
        xhr.onload = () => {
          if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response);
          else {
            if (xhr.status === 401) window.dispatchEvent(new Event("session-expired"));
            reject(new Error(xhr.response?.detail || `Upload fehlgeschlagen (${xhr.status}).`));
          }
        };
        xhr.onerror = () => reject(new Error("Verbindung beim Upload unterbrochen. Der Jobstatus wird erneut geprüft."));
        xhr.onabort = () => reject(new Error("Übertragung abgebrochen."));
        xhr.onloadend = () => signal.removeEventListener("abort", abort);
        signal.addEventListener("abort", abort);
        if (signal.aborted) { reject(new Error("Übertragung abgebrochen.")); return; }
        xhr.send(form);
      }),
    fileUrl: (path: string) => `${path}${path.includes("?") ? "&" : "?"}workspace_id=${encodeURIComponent(workspace.id)}`,
  }), [workspace.id]);
}

export const errorText = (error: unknown) => error instanceof Error
  ? error.message : "Etwas ist schiefgegangen. Bitte erneut versuchen.";
