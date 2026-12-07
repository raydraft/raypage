import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";

async function setup(page: import("@playwright/test").Page, name: string) {
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const ws = await (await page.request.post("/api/workspaces", { data: { name } })).json();
  await page.route("**/title-suggestion", route => route.fulfill({ json: {
    title: "Testwerke · Rechnung · 2026",
    fields: { sender: "Testwerke", designation: "Rechnung", document_date: "2026" },
  } }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  return { "X-Workspace-ID": ws.id };
}

test("separate uploads go directly to classification and continue one by one", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); d.new_page().insert_text((60,90), 'Fiktive Rechnung fuer die direkte Klassifizierung 2026.'); d.save('../.work/single-capture.pdf'); d.close()"]);
  const headers = await setup(page, "Einzelne Uploads");
  const buffer = fs.readFileSync("../.work/single-capture.pdf");
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles([
    { name: "Rechnung-A.pdf", mimeType: "application/pdf", buffer },
    { name: "Rechnung-B.pdf", mimeType: "application/pdf", buffer },
  ]);
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  await expect(page.locator(".scan-page-row")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Weiter zur Erfassung", exact: true })).toHaveCount(0);
  await page.getByLabel("Bezeichnung", { exact: true }).fill("Eigene Bezeichnung");
  await page.screenshot({ path: "../.work/upload-single-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/upload-single-mobile.png", fullPage: true });
  expect(await page.getByRole("dialog").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();

  // A failure after the single-document plan was locked must preserve fields and
  // allow a retry without creating a duplicate or returning to page selection.
  await page.route("**/scan-imports/*/items/*", route => route.fulfill({ status: 503, json: { detail: "Test: Speichern fehlgeschlagen" } }));
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Speichern fehlgeschlagen");
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Eigene Bezeichnung");
  await expect(page.getByRole("button", { name: "Scan manuell aufteilen / Seiten prüfen", exact: true })).toBeDisabled();
  await page.unroute("**/scan-imports/*/items/*");
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  await expect(page.locator(".scan-page-row")).toHaveCount(0);
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toHaveCount(0);
  const documents = await (await page.request.get("/api/documents", { headers })).json();
  expect(documents).toHaveLength(2);
  expect(documents.map((d: { designation: string }) => d.designation).sort()).toEqual(["Eigene Bezeichnung", "Rechnung"]);
  expect(documents.every((d: { version_count: number }) => d.version_count === 1)).toBeTruthy();
  expect(await (await page.request.get("/api/documents?trashed=true", { headers })).json()).toHaveLength(0);
  await expect.poll(async () => (await (await page.request.get("/api/upload-jobs", { headers })).json()).length).toBe(0);
  await page.getByRole("button", { name: "Dokumente", exact: true }).click();
  await page.getByRole("button", { name: /Eigene Bezeichnung.*Seiten?/ }).click();
  await expect(page.getByRole("button", { name: /Scan.*aufteilen|Angaben erfassen/ })).toHaveCount(0);
});

test("missed separators can be corrected during upload, with blank exclusion enabled", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); d.new_page().insert_text((60,90), 'Fiktive Rechnung A mit ausreichend Text.'); d.new_page().insert_text((60,90), 'Fiktiver Brief B mit ausreichend Text.'); d.new_page(); d.save('../.work/no-markers.pdf'); d.close()"]);
  const headers = await setup(page, "Manuelle Aufteilung im Upload");
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles("../.work/no-markers.pdf");
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  await expect(page.getByRole("switch", { name: "Leerseiten ausschließen" })).toBeChecked();
  await expect(page.getByText("1 mögliche Leerseiten werden beim Speichern ausgeschlossen: 3.")).toBeVisible();
  await page.getByRole("button", { name: "Scan manuell aufteilen / Seiten prüfen", exact: true }).click();
  await expect(page.locator(".scan-page-row")).toHaveCount(3);
  await expect(page.getByLabel("Seite 3 ausschließen", { exact: true })).toBeChecked();
  await page.getByLabel("Neues Dokument ab Seite 2", { exact: true }).check();
  await expect(page.getByRole("heading", { name: "Ergebnis: 2 Dokumente · 1 Seite ausgeschlossen" })).toBeVisible();
  await page.getByLabel("Ich habe die Seiten geprüft und bestätige diese Aufteilung.").check();
  await page.getByRole("button", { name: "Weiter zur Erfassung", exact: true }).click();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  await page.getByRole("button", { name: "Speichern & weiter", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokument 2 von 2" })).toBeVisible();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toHaveCount(0);
  const documents = await (await page.request.get("/api/documents", { headers })).json();
  expect(documents).toHaveLength(2);
  expect(documents.every((d: { latest_version: { page_count: number } }) => d.latest_version.page_count === 1)).toBeTruthy();
  expect(await (await page.request.get("/api/documents?trashed=true", { headers })).json()).toHaveLength(1);
});

for (const exclude of [false, true]) test(`single document keeps one group when toggling leading/trailing blanks (${exclude})`, async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); d.new_page(); d.new_page().insert_text((60,90), 'Fiktiver Brief mit ausreichend Text und leeren Seiten.'); d.new_page(); d.save('../.work/blank-single.pdf'); d.close()"]);
  const headers = await setup(page, "Einzeldokument mit Leerseiten");
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles("../.work/blank-single.pdf");
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Rechnung");
  const original = (await (await page.request.get("/api/documents", { headers })).json())[0];
  const blanks = page.getByRole("switch", { name: "Leerseiten ausschließen" });
  await expect(blanks).toBeChecked();
  await blanks.uncheck();
  await page.getByRole("button", { name: "Nächste Dokumentseite" }).click();
  await page.getByRole("button", { name: "Nächste Dokumentseite" }).click();
  await expect(page.getByAltText("Originalseite 3", { exact: true })).toBeVisible();
  if (exclude) {
    await blanks.check();
    await expect(page.getByAltText("Originalseite 2", { exact: true })).toBeVisible();
  }
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toHaveCount(0);
  const documents = await (await page.request.get("/api/documents", { headers })).json();
  expect(documents).toHaveLength(1);
  expect(documents[0].latest_version.page_count).toBe(exclude ? 1 : 3);
  expect(documents[0].capture_pending).toBe(false);
  if (!exclude) expect(documents[0].id).toBe(original.id);
  expect(await (await page.request.get("/api/documents?trashed=true", { headers })).json()).toHaveLength(exclude ? 1 : 0);
});
