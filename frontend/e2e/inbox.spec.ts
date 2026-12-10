import { test, expect } from "@playwright/test";

test("owner assigns, pauses and disconnects an approved incoming folder", async ({ page }, testInfo) => {
  const auth = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${auth.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Fiktiver Eingang" } })).json();
  let binding: { source_id: string; enabled: boolean; authorized: boolean; last_checked: string } | null = null;
  const calls: string[] = [];
  await page.route(`**/api/workspaces/${workspace.id}/inbox`, async route => {
    const method = route.request().method(); calls.push(method);
    if (method === "PUT") binding = { ...route.request().postDataJSON(), authorized: true, last_checked: "2026-12-10T16:15:46Z" };
    if (method === "DELETE") {
      binding = null; return route.fulfill({ status: 204 });
    }
    await route.fulfill({ json: { choices: [{ id: "scanner", label: "Büroscanner" }], binding, recent: [] } });
  });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  await page.getByRole("button", { name: "Workspaces verwalten" }).click();
  await expect(page.locator(".inbox-settings")).toContainText("Büroscanner");
  await expect(page.getByLabel("Freigegebener Eingangsordner")).toHaveCount(0);
  await page.getByRole("button", { name: "Ordner zuordnen und aktivieren" }).click();
  await expect(page.locator(".inbox-settings").getByRole("status")).toContainText("Aktiv");
  const dialog = page.getByRole("dialog", { name: "Workspaces verwalten" });
  await expect(dialog.getByLabel("Workspace-Name")).not.toBeVisible();
  await expect(dialog.getByLabel("E-Mail des neuen Mitglieds")).not.toBeVisible();
  await expect(dialog.locator(".budget-summary strong")).toHaveCount(2);
  await dialog.screenshot({ path: testInfo.outputPath("workspace-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  await dialog.screenshot({ path: testInfo.outputPath("workspace-mobile.png") });
  await dialog.locator("summary").filter({ hasText: "Hinweise zum Import" }).click();
  await expect(dialog.getByText("Pausieren und Aufheben stoppen", { exact: false })).toBeVisible();
  await dialog.locator("summary").filter({ hasText: "Hinweise zum Import" }).click();
  await page.getByRole("button", { name: "Übernahme pausieren" }).click();
  await expect(page.locator(".inbox-settings").getByRole("status")).toContainText("Pausiert");
  await page.getByRole("button", { name: "Übernahme fortsetzen" }).click();
  await expect(page.locator(".inbox-settings").getByRole("status")).toContainText("Aktiv");
  await page.getByRole("button", { name: "Zuordnung aufheben" }).click();
  await expect(page.getByRole("button", { name: "Zuordnung aufheben" })).toHaveCount(0);
  await expect(page.locator(".inbox-settings")).toContainText("Die Dateien im Ordner bleiben unverändert");
  expect(calls.filter(method => method === "PUT")).toHaveLength(3);
  expect(calls).toContain("DELETE");
});


test("incoming panel exposes folder failures, review work and compact settings", async ({ page }) => {
  await page.request.post("/api/auth/login", { data: { email: "owner@example.test", password: "workspace-test-password" } });
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Eingang UX" } })).json();
  await page.route(`**/api/workspaces/${workspace.id}/inbox`, route => route.fulfill({ json: {
    choices: [{ id: "scanner", label: "Büroscanner" }],
    binding: { source_id: "scanner", authorized: true, enabled: true,
      last_checked: "2026-12-07T10:00:00Z", error: "Nicht übernommen: Leer.pdf: Die Datei ist leer." },
    recent: [],
  } }));
  await page.route("**/api/upload-jobs", route => route.fulfill({ json: [{
    id: "synthetic-job", filename: "Fiktiver Scan.pdf", status: "done", stage: "done", page: 1, total_pages: 1,
    origin: "inbox", needs_review: true, available: true, is_new_document: true,
  }] }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  const entrance = page.getByRole("button", { name: /^Eingang und Aufträge/ });
  await expect(entrance).toContainText("1 zu prüfen");
  await expect(entrance).toContainText("Ordnerfehler");
  await entrance.click();
  await expect(page.getByRole("alert")).toContainText("Leer.pdf: Die Datei ist leer.");
  await expect(page.getByText("Aus Eingangsordner", { exact: true })).toBeVisible();
  await expect(page.getByText("Bereit zum Prüfen", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Ordnereinstellungen öffnen" }).click();
  await expect(page.getByRole("button", { name: "Ordner zuordnen und aktivieren" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Übernahme pausieren" })).toBeVisible();
  await page.getByRole("button", { name: "Zurück zum Eingang" }).click();
  await page.getByRole("button", { name: "Minimieren", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await entrance.click();
  await page.screenshot({ path: "../.work/inbox-ux-mobile.png", fullPage: true });
});
