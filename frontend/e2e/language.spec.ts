import { test, expect, Page } from "@playwright/test";

async function english(page: Page) {
  await page.addInitScript(() => localStorage.setItem("raypage.language", "en"));
}

async function archive(page: Page) {
  await page.route("**/api/admin/status", route => route.fulfill({ json: { is_operator: false } }));
  await page.route("**/api/workspaces/*/events?*", route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route("**/api/auth/status", route => route.fulfill({ json: {
    setup_required: false, user: { id: "language-user", email: "reader@example.test" },
  } }));
  await page.route("**/api/workspaces", route => route.fulfill({ json: [{
    id: "language-workspace", name: "Familienarchiv", role: "owner", member_count: 1,
  }] }));
  await page.route("**/api/workspaces/*/inbox", route => route.fulfill({ json: { choices: [], binding: null, recent: [] } }));
  await page.route("**/api/conversations", route => route.fulfill({ json: [] }));
  await page.route("**/api/upload-jobs", route => route.fulfill({ json: [] }));
  await page.route("**/api/documents", route => route.fulfill({ json: [{
    id: "document", title: "Dokumente", version_count: 1, created_at: "2026-03-12T12:00:00Z",
    latest_version: { id: "version", number: 1, filename: "Abbrechen.pdf", page_count: 1, created_at: "2026-03-12T12:00:00Z", index_status: "ready" },
  }] }));
  await page.route("**/api/documents?trashed=true", route => route.fulfill({ json: [] }));
  await page.route("**/api/health", route => route.fulfill({ json: { configured: true, provider: "ollama" } }));
}

test("English navigation, dates and dialogs preserve document names and answer text", async ({ page }) => {
  await english(page);
  await archive(page);
  await page.route("**/api/chat", route => route.fulfill({ json: {
    conversation_id: null, answer: "Abbrechen", citations: [], checks: [{ status: "unconfirmed", reason: "unchecked" }],
    warnings: ["Die inhaltliche Prüfung der Antwort war nicht vollständig verfügbar. Bitte lies die markierten Aussagen in den Quellen nach."],
    message_id: "answer", chat_usage: { input_tokens: 1200, output_tokens: 30, total_tokens: 1230 },
  } }));
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("combobox", { name: "Switch workspace" })).toContainText("Familienarchiv");
  await expect(page.locator(".app-footer")).toContainText("AI configured");
  await page.getByRole("button", { name: "Documents", exact: true }).click();
  const library = page.getByRole("dialog", { name: "Your documents" });
  await expect(library.locator(".document-name strong")).toHaveText("Dokumente");
  await expect(library).toContainText("12 Mar 2026");
  await expect(library.getByRole("button", { name: "“Dokumente”: repeat text recognition" })).toBeVisible();
  await library.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("textbox", { name: "Question about your documents" }).fill("What does this document say?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".answer-text p.unconfirmed")).toHaveText("Abbrechen The content of this statement was not checked.");
  await expect(page.locator(".answer-label")).toHaveText("Not fully confirmed");
  await expect(page.locator(".info-box")).toContainText("The content check of this answer was not fully available.");
  await expect(page.locator(".token-usage")).toContainText("1,230 total");
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Add documents" })).toContainText("Open & print separator sheet");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test("English sign-in errors and background job warnings use the catalog", async ({ page }) => {
  await english(page);
  await page.route("**/api/auth/status", route => route.fulfill({ json: { setup_required: false, user: null } }));
  await page.route("**/api/auth/login", route => route.fulfill({ status: 401, json: { detail: "E-Mail oder Passwort ist falsch." } }));
  await page.goto("/");
  await page.getByLabel("Email address").fill("reader@example.test");
  await page.getByLabel("Password", { exact: true }).fill("fictional-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Incorrect email or password.");
  await archive(page);
  await page.route("**/api/upload-jobs", route => route.fulfill({ json: [{
    id: "job", filename: "Dokumente.pdf", status: "failed", stage: "failed", page: 0, total_pages: 1,
    error: "Die Verarbeitung ist fehlgeschlagen. Bitte lade die Datei erneut hoch.",
    warning: "Das Dokument wurde gespeichert, konnte aber nicht semantisch indexiert werden. Die Stichwortsuche bleibt verfügbar. 2 Seite(n) wurden per OCR erkannt; die Erkennung kann Fehler enthalten.",
  }] }));
  await page.goto("/");
  await page.getByRole("button", { name: /^Inbox and jobs/ }).click();
  await expect(page.locator(".job-heading strong")).toHaveText("Dokumente.pdf");
  await expect(page.locator(".job-error")).toHaveText("Processing failed. Please upload the file again.");
  await expect(page.locator(".job-warning")).toContainText("2 page(s) were recognized using OCR");
  await expect(page.locator(".job-warning")).toContainText("The document was saved, but semantic indexing failed. Keyword search remains available.");
});

test("inbox error summaries preserve arbitrary filenames and workspace boot errors translate", async ({ page }) => {
  await english(page);
  await archive(page);
  await page.route("**/api/workspaces/*/inbox", route => route.fulfill({ json: {
    choices: [{ id: "scanner", label: "Büroscanner" }], recent: [],
    binding: { source_id: "scanner", enabled: true, authorized: true,
      error: "Nicht übernommen: A.  Nicht gefunden. B.pdf: Die Datei ist leer. Weitere Dateien werden verarbeitet." },
  } }));
  await page.goto("/");
  await page.getByRole("button", { name: /^Inbox and jobs/ }).click();
  const alert = page.locator(".inbox-summary [role=alert]");
  await expect(alert).toContainText("Not imported:");
  expect(await alert.textContent()).toContain("A.  Nicht gefunden. B.pdf");
  await expect(alert).toContainText("More files are being processed.");
  await page.route("**/api/workspaces", route => route.fulfill({ status: 503, json: { detail: "Die Anfrage ist zu groß." } }));
  await page.reload();
  await expect(page.locator(".boot")).toContainText("The request is too large.");
});

test("German fallback and unavailable browser storage do not prevent startup", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("raypage.language", "unsupported");
    const original = Storage.prototype.getItem;
    Storage.prototype.getItem = function(key) {
      if (key === "raypage.language") throw new DOMException("Unavailable", "SecurityError");
      return original.call(this, key);
    };
  });
  await archive(page);
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "de");
  await expect(page.getByRole("button", { name: "Dokumente", exact: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Frage an deine Dokumente" })).toBeVisible();
});

test("language changes preserve drafts and dialogs and update accessibility labels", async ({ page }) => {
  await archive(page);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Frage an deine Dokumente" }).fill("Meine unveränderte Frage");
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.evaluate(() => {
    localStorage.setItem("raypage.language", "en");
    window.dispatchEvent(new StorageEvent("storage", { key: "raypage.language", newValue: "en" }));
  });
  await expect(page.getByRole("dialog", { name: "Add documents" })).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Question about your documents" })).toHaveValue("Meine unveränderte Frage");
  await page.reload();
  await expect(page.getByRole("button", { name: "Documents", exact: true })).toBeVisible();
});
