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
  await page.getByRole("button", { name: "Update verfügbar", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Updates", exact: true });
  await expect(dialog).toContainText("python3 scripts/update.py --version 0.2.0");
  await expect(dialog).toContainText("Ohne erfolgreiches Backup wird das Update nicht installiert.");
  await expect(dialog).toContainText(".work/update-backups");
  await expect(dialog.getByRole("link", { name: "Update-Anleitung" })).toHaveAttribute("href", /\/v0.2.0\/docs\/UPDATES.md$/);
  await expect(dialog.getByRole("button", { name: "Jetzt aktualisieren" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByLabel("Sprache", { exact: true }).selectOption("en");
  await page.getByRole("button", { name: "Update available", exact: true }).click();
  await expect(dialog).toContainText("The update is not installed without a successful backup.");
});

test("failed update check does not claim that the installation is current", async ({ page }) => {
  await login(page);
  await page.route("**/api/admin/updates", route => route.fulfill({ json: {
    installed: "0.1.1", status: "unavailable", latest: null, checked_at: null,
  } }));
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: "Updates", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Updates", exact: true });
  await expect(dialog.getByRole("alert")).toContainText("konnte nicht geprüft werden");
  await expect(dialog).not.toContainText("Du verwendest die aktuelle");
  await expect(dialog.locator("pre")).toHaveCount(0);
});

test("offline update settings remain usable without release metadata", async ({ page }) => {
  await login(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: "Updates", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Updates", exact: true })).toContainText("auf diesem Server deaktiviert");
});
