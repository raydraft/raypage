import { test, expect } from "@playwright/test";

async function login(page: import("@playwright/test").Page) {
  const setup = (await (await page.request.get("/api/auth/status")).json()).setup_required;
  expect((await page.request.post(`/api/auth/${setup ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  })).ok()).toBeTruthy();
}

test("release notice explains the mandatory backup and host update command in both languages", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/updates", route => route.fulfill({ json: {
    installed: "0.1.1", status: "available", checked_at: "2026-12-08T12:00:00Z",
    latest: { version: "0.2.0", url: "https://github.com/raydraft/raypage/releases/tag/v0.2.0",
      instructions_url: "https://github.com/raydraft/raypage/blob/v0.2.0/docs/UPDATES.md" },
  } }));
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: /^Einstellungen/ }).click();
  await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Updates", exact: true }).click();
  const dialog = page.getByRole("region", { name: "Updates", exact: true });
  await expect(dialog).toContainText("python3 scripts/update.py --version 0.2.0");
  await expect(dialog).toContainText("Ohne erfolgreiches Backup wird das Update nicht installiert.");
  await expect(dialog).toContainText(".work/update-backups");
  await expect(dialog.getByRole("link", { name: "Update-Anleitung" })).toHaveAttribute("href", /\/v0.2.0\/docs\/UPDATES.md$/);
  await expect(dialog.getByRole("button", { name: "Jetzt aktualisieren" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByLabel("Sprache", { exact: true }).selectOption("en");
  await page.getByRole("button", { name: /^Settings/ }).click();
  await page.getByRole("navigation", { name: "Settings sections" }).getByRole("button", { name: "Updates", exact: true }).click();
  await expect(dialog).toContainText("The update is not installed without a successful backup.");
});

test("failed update check does not claim that the installation is current", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/updates", route => route.fulfill({ json: {
    installed: "0.1.1", status: "unavailable", latest: null, checked_at: null,
  } }));
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: /^Einstellungen/ }).click();
  await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Updates", exact: true }).click();
  const dialog = page.getByRole("region", { name: "Updates", exact: true });
  await expect(dialog.getByRole("alert")).toContainText("konnte nicht geprüft werden");
  await expect(dialog).not.toContainText("Du verwendest die aktuelle");
  await expect(dialog.locator("pre")).toHaveCount(0);
});

test("offline update settings remain usable without release metadata", async ({ page }) => {
  await login(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: /^Einstellungen/ }).click();
  await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Updates", exact: true }).click();
  await expect(page.getByRole("region", { name: "Updates", exact: true })).toContainText("auf diesem Server deaktiviert");
  await expect(page.getByRole("button", { name: "Jetzt prüfen", exact: true })).toBeDisabled();
});

test("manual check refreshes a cached result and prevents repeated clicks", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/updates", route => route.fulfill({ json: {
    installed: "0.1.1", status: "current", latest: null, checked_at: "2026-12-08T10:00:00Z", retry_after: 0,
  } }));
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  await page.route("**/api/admin/updates/check", async route => {
    calls++; expect(route.request().method()).toBe("POST"); await ready;
    await route.fulfill({ json: { installed: "0.1.1", status: "available", checked_at: "2026-12-08T12:00:00Z", retry_after: 60,
      latest: { version: "0.2.0", url: "https://github.com/raydraft/raypage/releases/tag/v0.2.0", instructions_url: "https://github.com/raydraft/raypage/blob/v0.2.0/docs/UPDATES.md" } } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: /^Einstellungen/ }).click();
  await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Updates", exact: true }).click();
  await page.getByRole("button", { name: "Jetzt prüfen", exact: true }).click();
  await expect(page.getByRole("button", { name: "Wird geprüft …", exact: true })).toBeDisabled();
  release();
  const dialog = page.getByRole("region", { name: "Updates", exact: true });
  await expect(dialog).toContainText("Version 0.2.0 ist verfügbar.");
  await expect(dialog).toContainText("Erneute Prüfung in");
  await expect(page.getByRole("button", { name: "Jetzt prüfen", exact: true })).toBeDisabled();
  expect(calls).toBe(1);
});

test("failed manual request hides a stale current claim", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/updates", route => route.fulfill({ json: {
    installed: "0.1.1", status: "current", latest: null, checked_at: null,
  } }));
  await page.route("**/api/admin/updates/check", route => route.abort());
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: /^Einstellungen/ }).click();
  await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Updates", exact: true }).click();
  await page.getByRole("button", { name: "Jetzt prüfen", exact: true }).click();
  const dialog = page.getByRole("region", { name: "Updates", exact: true });
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(dialog).not.toContainText("Du verwendest die aktuelle");
  await expect(page.getByRole("button", { name: "Jetzt prüfen", exact: true })).toBeEnabled();
});

test("an upgraded instance without an operator shows actionable setup help", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/status", route => route.fulfill({ json: { is_operator: false, operator_setup_required: true } }));
  await page.goto("/");
  await page.getByRole("button", { name: "Betreiber fehlt", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Betreiber einrichten", exact: true });
  await expect(dialog).toContainText("Für diese Instanz wurde noch kein aktiver Betreiber eingerichtet.");
  await expect(dialog.getByRole("link", { name: "Anleitung zur Betreiber-Einrichtung" })).toHaveAttribute("href", /#account-administration$/);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await expect(page.getByRole("button", { name: /^Einstellungen/ })).toHaveCount(0);
  await page.getByLabel("Sprache", { exact: true }).selectOption("en");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "No operator", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Set up an operator", exact: true })).toContainText("No active operator has been set up");
});
