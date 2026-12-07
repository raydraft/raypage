import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs/promises";

test("fictional showcase renders a source and keeps source/license links accessible", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline illustration, simulated inference.");
  await page.goto("/");
  const sourceLink = page.getByRole("link", { name: "Quellcode", exact: true });
  await expect(sourceLink).toHaveAttribute("href", "https://github.com/raydraft/raypage");
  await expect(sourceLink).toHaveAttribute("target", "_blank");
  await expect(sourceLink).not.toHaveAttribute("download");
  execFileSync("../.venv/bin/python", ["../scripts/generate_demo.py", "../.work/showcase-fixtures"]);
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Mein Archiv" } })).json();
  const headers = { "X-Workspace-ID": ws.id };
  const upload = await page.request.post("/api/documents", { headers, multipart: {
    title: "Musterstadtwerke · Stromabrechnung · 2025",
    file: { name: "strom-2025.pdf", mimeType: "application/pdf", buffer: await fs.readFile("../.work/showcase-fixtures/demo_strom_2025_v2_korrigiert.pdf") },
  } });
  expect(upload.ok()).toBeTruthy();
  const doc = await upload.json();
  const source = await (await page.request.get(`/api/versions/${doc.version.id}/pages/2`, { headers })).json();
  const block = source.blocks.find((b: { text: string }) => b.text.includes("Gesamtbetrag"));
  expect(block).toBeTruthy();
  const quote = "Gesamtbetrag 2025 (brutto): 1.198,60 EUR";
  execFileSync("../.venv/bin/python", ["-c",
    "import pymupdf as fitz,json; from pathlib import Path; d=fitz.open('../.work/showcase-fixtures/demo_strom_2025_v2_korrigiert.pdf'); p=d[1]; Path('../.work/showcase-boxes.json').write_text(json.dumps([[r.x0/p.rect.width,r.y0/p.rect.height,r.x1/p.rect.width,r.y1/p.rect.height] for r in p.search_for('Gesamtbetrag 2025 (brutto): 1.198,60 EUR')]))",
  ]);
  const boxes = JSON.parse(await fs.readFile("../.work/showcase-boxes.json", "utf8"));
  expect(boxes.length).toBeGreaterThan(0);
  // Only the model reply is simulated. The PDF, page geometry and UI are real.
  await page.route("**/api/chat", route => route.fulfill({ json: {
    conversation_id: "illustration", message_id: "illustration-answer",
    answer: "Deine Stromkosten für 2025 betrugen laut korrigierter Jahresabrechnung 1.198,60 EUR. [1]",
    warnings: [], citations: [{ id: 1, document_id: doc.document.id, version_id: doc.version.id,
      title: "Musterstadtwerke · Stromabrechnung · 2025", version: 1, page: 2,
      quote, boxes, is_latest: true }],
  } }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByLabel("Frage an deine Dokumente").fill("Wie hoch waren meine Stromkosten 2025?");
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toContainText("1.198,60 EUR");
  await page.locator(".source-card").first().click();
  await expect(page.locator(".pdf-highlight").first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Quellcode", exact: true })).toBeVisible();
  await expect(sourceLink).toHaveAttribute("href", "https://github.com/raydraft/raypage");
  await expect(page.getByRole("link", { name: "AGPL-3.0", exact: true })).toHaveAttribute("href", "/api/license");
  await page.waitForFunction(() => Array.from(document.querySelectorAll<HTMLImageElement>(".pdf-page img")).every(i => i.complete && i.naturalWidth > 0));
  await page.screenshot({ path: "../.work/raypage-showcase.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("link", { name: "Quellcode", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.screenshot({ path: "../.work/raypage-release-mobile.png", fullPage: true });
});
