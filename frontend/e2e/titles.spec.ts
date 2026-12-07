import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs/promises";

async function openScan(page: Page, plain = false) {
  if (plain) execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); [(d.new_page().insert_text((60,90), 'Fiktives Testdokument Seite '+str(i))) for i in range(1,5)]; d.save('../.work/title-fixture.pdf'); d.close()"]);
  else execFileSync("../.venv/bin/python", ["../scripts/generate_scan_fixture.py", "../.work/title-fixture.pdf"]);
  const setup = (await (await page.request.get("/api/auth/status")).json()).setup_required;
  await page.request.post(`/api/auth/${setup ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Titel-Test" } })).json();
  const headers = { "X-Workspace-ID": ws.id };
  const uploaded = await page.request.post("/api/upload-jobs", { headers, multipart: {
    request_id: crypto.randomUUID(), title: "Teststapel", file: { name: "stapel.pdf", mimeType: "application/pdf", buffer: await fs.readFile("../.work/title-fixture.pdf") },
  } });
  expect(uploaded.ok()).toBeTruthy();
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByRole("button", { name: /^Eingang und Aufträge/ }).click();
  await page.getByRole("button", { name: "Prüfen & erfassen", exact: true }).click();
  if (plain) await expect(page.getByLabel("Bezeichnung", { exact: true })).toBeVisible();
  else await expect(page.locator(".scan-page-row")).toHaveCount(8);
  return { headers, original: (await (await page.request.get("/api/documents", { headers })).json())[0] };
}

async function nextStep(page: Page) {
  await page.getByLabel("Ich habe die Seiten geprüft und bestätige diese Aufteilung.").check();
  await page.getByRole("button", { name: "Weiter zur Erfassung", exact: true }).click();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toBeVisible();
}

test("late AI fills only untouched fields of the current document", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline provider simulation.");
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const requests: string[] = [];
  await page.route("**/title-suggestion", async route => {
    const key = route.request().postDataJSON().pages.join(","); requests.push(key);
    if (key === "3,4") await held;
    await route.fulfill({ json: { title: "KI-Titel", fields: {
      sender: key === "7" ? "Beispielamt" : "Stadtwerke", designation: key === "7" ? "Brief" : "Rechnung", document_date: "2026",
    }, warning: null } }).catch(() => {});
  });
  const { headers } = await openScan(page);
  expect(requests).toEqual([]);
  await nextStep(page);
  await expect.poll(() => requests).toEqual(["3,4"]);
  await page.getByLabel("Bezeichnung", { exact: true }).fill("Eigene Bezeichnung");
  release();
  await expect(page.getByLabel("Absender", { exact: true })).toHaveValue("Stadtwerke");
  await expect(page.getByLabel("Datum / Zeitraum", { exact: true })).toHaveValue("2026");
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Eigene Bezeichnung");
  await page.screenshot({ path: "../.work/capture-fields-desktop.png", fullPage: true });
  await page.getByRole("button", { name: "Speichern & weiter" }).click();
  await expect(page.getByRole("heading", { name: "Dokument 2 von 2" })).toBeVisible();
  await expect(page.getByLabel("Absender", { exact: true })).toHaveValue("Beispielamt");
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Brief");
  expect(requests).toEqual(["3,4", "7"]);
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).not.toBeVisible();
  const docs = await (await page.request.get("/api/documents", { headers })).json();
  expect(docs.map((d: { designation: string }) => d.designation).sort()).toEqual(["Brief", "Eigene Bezeichnung"]);
});

test("a delayed answer cannot leak into the next item and failed suggestions retry", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline provider simulation.");
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let secondCalls = 0; let firstStarted = false;
  await page.route("**/title-suggestion", async route => {
    const key = route.request().postDataJSON().pages.join(",");
    if (key === "3,4") {
      firstStarted = true; await held;
      await route.fulfill({ json: { title: "Veraltet", fields: { sender: "Veraltet", designation: "Veraltet", document_date: "1900" } } }).catch(() => {});
    } else if (++secondCalls === 1) await route.fulfill({ json: { title: null, warning: "Kein Vorschlag verfügbar." } });
    else await route.fulfill({ json: { title: "Aktuell", fields: { sender: "Beispielamt", designation: "Brief", document_date: "2026" } } });
  });
  await openScan(page); await nextStep(page);
  await expect.poll(() => firstStarted).toBeTruthy();
  await page.getByLabel("Bezeichnung", { exact: true }).fill("Manuell erstes Dokument");
  await page.getByRole("button", { name: "Speichern & weiter" }).click();
  await expect(page.getByRole("heading", { name: "Dokument 2 von 2" })).toBeVisible();
  release();
  await expect(page.getByText("Kein Vorschlag verfügbar.", { exact: true })).toBeVisible();
  await page.getByLabel("Datum / Zeitraum", { exact: true }).fill("Eigener Zeitraum");
  await page.getByRole("button", { name: "KI-Angaben erneut versuchen" }).click();
  await expect(page.getByLabel("Absender", { exact: true })).toHaveValue("Beispielamt");
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Brief");
  await expect(page.getByLabel("Datum / Zeitraum", { exact: true })).toHaveValue("Eigener Zeitraum");
  await expect(page.locator('input[value="Veraltet"]')).toHaveCount(0);
});

test("manual boundaries survive trailing page exclusion and reinclusion", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  let calls = 0;
  await page.route("**/title-suggestion", route => { calls++; return route.fulfill({ json: { title: null } }); });
  await openScan(page, true);
  await expect.poll(() => calls).toBe(1);
  await page.getByRole("button", { name: "Scan manuell aufteilen / Seiten prüfen", exact: true }).click();
  await page.getByLabel("Neues Dokument ab Seite 3", { exact: true }).check();
  await page.getByLabel("Seite 2 ausschließen", { exact: true }).check();
  await page.getByLabel("Seite 2 ausschließen", { exact: true }).uncheck();
  await expect(page.locator(".scan-planned-group").nth(0)).toContainText("Originalseiten: 1, 2");
  await expect(page.locator(".scan-planned-group").nth(1)).toContainText("Originalseiten: 3, 4");
  expect(calls).toBe(1);
});

test("one document without separators updates original and failed save stays editable", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  await page.route("**/title-suggestion", route => route.fulfill({ json: { title: null, warning: "Manuell erfassen" } }));
  const { headers, original } = await openScan(page, true);
  await expect(page.getByRole("heading", { name: "Dokument 1 von 1" })).toBeVisible();
  await page.getByRole("switch", { name: "KI-Angaben vorschlagen" }).uncheck();
  await page.getByLabel("Bezeichnung", { exact: true }).fill("Vertrag");
  await page.getByLabel("Absender", { exact: true }).fill("Testfirma");
  await page.getByLabel("Datum / Zeitraum", { exact: true }).fill("2024–2026");
  await page.route("**/scan-imports/*/items/*", route => route.fulfill({ status: 503, json: { detail: "Speichern fehlgeschlagen. Erneut versuchen." } }), { times: 1 });
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Speichern fehlgeschlagen");
  await expect(page.getByRole("heading", { name: "Dokument 1 von 1" })).toBeVisible();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toHaveValue("Vertrag");
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).not.toBeVisible();
  const docs = await (await page.request.get("/api/documents", { headers })).json();
  expect(docs).toHaveLength(1);
  expect(docs[0]).toMatchObject({ id: original.id, sender: "Testfirma", designation: "Vertrag", document_date: "2024–2026", capture_pending: false });
  expect(await (await page.request.get("/api/documents?trashed=true", { headers })).json()).toHaveLength(0);
  await expect(page.locator(".document-metadata")).toContainText("2024–2026");
});

test("closing and switching workspace aborts late suggestions and keeps capture isolated", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline provider simulation.");
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let requested = false;
  await page.route("**/title-suggestion", async route => {
    requested = true; await held;
    await route.fulfill({ json: { title: "Late", fields: { sender: "Late", designation: "Late", document_date: "2000" } } }).catch(() => {});
  });
  const { headers, original } = await openScan(page);
  const other = await (await page.request.post("/api/workspaces", { data: { name: "Anderer Erfassungsbereich" } })).json();
  await nextStep(page);
  await expect.poll(() => requested).toBeTruthy();
  const capture = await (await page.request.get(`/api/versions/${original.latest_version.id}/scan-import`, { headers })).json();
  const foreignHeaders = { "X-Workspace-ID": other.id };
  expect((await page.request.get(`/api/versions/${original.latest_version.id}/scan-import`, { headers: foreignHeaders })).status()).toBe(404);
  expect((await page.request.post(`/api/scan-imports/${capture.id}/items/${capture.items[0].id}`, {
    headers: foreignHeaders, data: { sender: "Fremd", designation: "Fremd", document_date: "" },
  })).status()).toBe(404);
  await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).click();
  await page.reload();
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(other.id);
  release();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator('input[value="Late"]')).toHaveCount(0);
  expect(await (await page.request.get("/api/documents", { headers: foreignHeaders })).json()).toHaveLength(0);
  const unchanged = await (await page.request.get(`/api/versions/${original.latest_version.id}/scan-import`, { headers })).json();
  expect(unchanged.items.every((item: { saved: boolean }) => !item.saved)).toBe(true);
});

test("single-page upload opens capture without requiring a split", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); d.new_page().insert_text((60,90), 'Fiktives Einzelblatt'); d.save('../.work/single-capture-fixture.pdf'); d.close()"]);
  const setup = (await (await page.request.get("/api/auth/status")).json()).setup_required;
  await page.request.post(`/api/auth/${setup ? "setup" : "login"}`, { data: { email: "owner@example.test", password: "workspace-test-password" } });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Einzelblatt" } })).json();
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles("../.work/single-capture-fixture.pdf");
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toBeVisible();
  await expect(page.locator(".scan-page-row")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Weiter zur Erfassung", exact: true })).toHaveCount(0);
});
