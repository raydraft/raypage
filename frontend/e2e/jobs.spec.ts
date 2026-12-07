import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";

test("upload byte progress, minimize OCR, reload and open persisted result", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  execFileSync("../.venv/bin/python", ["-c", "import pymupdf as fitz; d=fitz.open(); d.new_page().insert_text((60,90), 'Fiktiver Brief fuer einen Hintergrundauftrag mit lesbarem Text.'); d.save('../.work/job-fixture.pdf'); d.close()"]);
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Hintergrundjobs" } })).json();
  const headers = { "X-Workspace-ID": ws.id };
  // Real upload/worker/database; hold only the displayed progress to exercise slow OCR deterministically.
  let showProcessing = true;
  await page.route("**/api/upload-jobs", async route => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const jobs = await response.json();
    if (showProcessing && Array.isArray(jobs)) for (const job of jobs) {
      job.status = "running"; job.stage = "ocr"; job.page = 1; job.total_pages = 3;
    }
    await route.fulfill({ response, json: jobs });
  });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false, latency: 0, downloadThroughput: 10_000_000, uploadThroughput: 40_000,
  });
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles({ name: "Hintergrundbrief.pdf", mimeType: "application/pdf",
    buffer: Buffer.concat([fs.readFileSync("../.work/job-fixture.pdf"), Buffer.from("\n% " + "x".repeat(300_000))]) });
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Eingang und Aufträge" })).toBeVisible();
  await expect(page.getByText(/Hochladen · \d+ %/)).toBeVisible();
  await expect(page.getByText(/MB übertragen/)).toBeVisible();
  await page.getByRole("button", { name: "Minimieren", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Eingang und Aufträge/ })).toBeVisible();
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1,
  });
  await page.getByRole("button", { name: /^Eingang und Aufträge/ }).click();
  await expect(page.getByText("Texterkennung (OCR) · Seite 2 von 3")).toBeVisible();
  await page.screenshot({ path: "../.work/jobs-ocr-desktop.png", fullPage: true });
  await page.getByRole("button", { name: "Minimieren", exact: true }).click();
  await page.locator(".composer textarea").fill("Ich kann währenddessen weiterarbeiten.");
  await page.reload();
  await page.getByRole("button", { name: /^Eingang und Aufträge/ }).click();
  await expect(page.getByText("Texterkennung (OCR) · Seite 2 von 3")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/jobs-ocr-mobile.png", fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  showProcessing = false;
  await expect(page.getByRole("button", { name: "Prüfen & erfassen", exact: true })).toBeVisible();
  expect((await (await page.request.get("/api/documents", { headers })).json()).length).toBe(1);
  await expect(page.getByRole("button", { name: "Hintergrundbrief.pdf: Auftrag ausblenden", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Prüfen & erfassen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
  expect((await (await page.request.get("/api/upload-jobs", { headers })).json()).length).toBe(1);
  await expect(page.getByLabel("Bezeichnung", { exact: true })).toBeVisible();
  await expect(page.locator(".scan-page-row")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("one failed file does not prevent the next file from completing", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  await page.request.post("/api/auth/login", { data: { email: "owner@example.test", password: "workspace-test-password" } });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Fehler im Stapel" } })).json();
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles([
    { name: "Kaputt.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-invalid") },
    { name: "Brief.pdf", mimeType: "application/pdf", buffer: fs.readFileSync("../.work/job-fixture.pdf") },
  ]);
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).click();
  await page.getByRole("button", { name: /^Eingang und Aufträge/ }).click();
  await expect(page.getByRole("alert")).toContainText("beschädigt");
  await page.getByRole("button", { name: "Kaputt.pdf: Auftrag ausblenden", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("button", { name: "Prüfen & erfassen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
});

test("renew OCR on an existing version without repeating capture", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  await page.request.post("/api/auth/login", { data: { email: "owner@example.test", password: "workspace-test-password" } });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Texterkennung erneuern" } })).json();
  const headers = { "X-Workspace-ID": ws.id };
  const uploaded = await (await page.request.post("/api/documents", { headers, multipart: {
    title: "Mein bestehendes Dokument",
    file: { name: "Brief.pdf", mimeType: "application/pdf", buffer: fs.readFileSync("../.work/job-fixture.pdf") },
  } })).json();
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByRole("button", { name: "Dokumente", exact: true }).click();
  await expect(page.getByRole("button", { name: "„Mein bestehendes Dokument“: Texterkennung erneuern", exact: true })).toBeVisible();
  await page.screenshot({ path: "../.work/documents-ocr-action.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/documents-ocr-action-mobile.png", fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.getByRole("button", { name: "„Mein bestehendes Dokument“: Texterkennung erneuern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Eingang und Aufträge" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Dokument öffnen", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prüfen & erfassen", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Dokument öffnen", exact: true }).click();
  await expect(page.locator(".document-title h2")).toHaveText("Mein bestehendes Dokument");
  await expect(page.getByRole("button", { name: /Texterkennung erneuern/ })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toHaveCount(0);
  const documents = await (await page.request.get("/api/documents", { headers })).json();
  expect(documents).toHaveLength(1);
  expect(documents[0].id).toBe(uploaded.document.id);
  expect(documents[0].version_count).toBe(1);
  expect(documents[0].latest_version.id).toBe(uploaded.version.id);
});
