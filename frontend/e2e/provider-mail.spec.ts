import { test, expect } from "@playwright/test";

async function login(page: import("@playwright/test").Page) {
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
}

test("login keeps license links without advertising the version or AI notice", async ({ page }) => {
  await page.goto("/");
  const footer = page.locator(".auth-page footer");
  await expect(footer.getByRole("link", { name: "AGPL-3.0" })).toBeVisible();
  await expect(footer).not.toContainText(/v\d+\.\d+\.\d+/);
  await expect(page.getByText(/Dokumente bleiben auf diesem Server/)).toHaveCount(0);
});

test("local provider can be configured without a token", async ({ page }) => {
  await login(page);
  await page.route("**/api/health", route => route.fulfill({ json: {
    ok: true, version: "0.1.0", configured: true, token_configured: false,
    provider: "ollama", chat_model: "fictional-chat", embedding_model: "fictional-embedding",
  } }));
  await page.goto("/");
  await expect(page.locator(".app-footer")).toContainText("Ollama");
  await expect(page.locator(".app-footer")).toContainText("KI konfiguriert");
  await expect(page.locator(".app-footer")).not.toContainText("unvollständig");
});

test("invitation mail is opt-in and delivery failure keeps the copyable link", async ({ page }) => {
  await login(page);
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Fiktiver Mailtest" } })).json();
  await page.route(`**/api/workspaces/${workspace.id}/invitation-options`, route => route.fulfill({ json: { email_available: true, public: "https://archive.example.org", local: "http://192.168.1.100:8002" } }));
  const requests: { email: string; send_email: boolean; require_mfa: boolean; address: string }[] = [];
  await page.route(`**/api/workspaces/${workspace.id}/invites`, async route => {
    if (route.request().method() !== "POST") return route.continue();
    const request = route.request().postDataJSON(); requests.push(request);
    // Deliberate UI fixture: no SMTP request or real email is sent.
    await route.fulfill({ json: { id: "fixture", email: request.email, token: "fictional-invitation-token",
      expires_at: "2027-01-01", email_delivery: request.send_email ? "failed" : "not_requested",
      email_error: request.send_email ? "Die E-Mail konnte nicht versendet werden. Bitte den Link weitergeben." : null,
    } });
  });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  await page.getByRole("button", { name: "Workspaces verwalten" }).click();
  await page.locator("summary").filter({ hasText: "Mitglied einladen" }).click();
  const checkbox = page.getByRole("checkbox", { name: "Einladung per E-Mail senden" });
  await expect(checkbox).not.toBeChecked();
  const options = page.locator(".workspace-invite .mail-choice");
  await expect(options).toHaveCount(2);
  for (const option of await options.all()) {
    await expect(option).toHaveCSS("display", "flex");
    await expect(option).toHaveCSS("flex-direction", "row");
    await expect(option.getByRole("checkbox")).toHaveCSS("width", "16px");
  }
  await page.getByLabel("E-Mail des neuen Mitglieds").fill("fictional@example.test");
  await page.getByRole("button", { name: "Einladungslink erstellen" }).click();
  expect(requests[0].send_email).toBe(false);
  expect(requests[0].address).toBe("public");
  expect(requests[0].require_mfa).toBe(false);
  await page.getByLabel("Adresse für den Einladungslink").selectOption("local");
  await page.getByRole("checkbox", { name: "Zwei-Faktor-Authentifizierung erforderlich" }).check();
  await checkbox.check();
  await page.getByLabel("E-Mail des neuen Mitglieds").fill("fictional@example.test");
  await page.getByRole("button", { name: "Einladung senden", exact: true }).click();
  expect(requests[1].send_email).toBe(true);
  expect(requests[1].address).toBe("local");
  expect(requests[1].require_mfa).toBe(true);
  await expect(page.getByRole("status")).toContainText("nicht versendet");
  await expect(page.getByRole("textbox", { name: "Einladungslink", exact: true })).toHaveValue(/#invite=fictional/);
  await expect(page.getByRole("button", { name: "Link kopieren" })).toBeVisible();
});
