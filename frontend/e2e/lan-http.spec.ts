import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";

const lanOrigin = "http://raypage.lan";
const uuidV4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

async function openLanWorkspace(page: Page, baseURL: string, withDocument = false) {
  const status = await (await page.request.get("/api/auth/status")).json();
  const login = await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  expect(login.ok()).toBeTruthy();
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "HTTP im LAN" } })).json();
  await page.context().addCookies((await page.context().cookies(baseURL)).map(cookie => ({ ...cookie, domain: "raypage.lan" })));
  // Keep the browser on a real insecure origin, while forwarding to the isolated
  // test server. Unlike localhost, this origin has no crypto.randomUUID.
  await page.route(`${lanOrigin}/**`, async route => {
    const url = new URL(route.request().url());
    const headers = await route.request().allHeaders();
    headers.host = new URL(baseURL).host;
    if (headers.origin) headers.origin = baseURL;
    const response = await route.fetch({ url: `${baseURL}${url.pathname}${url.search}`, headers });
    await route.fulfill({ response });
  });
  if (withDocument) await page.route("**/api/documents", route => route.fulfill({ json: [{
    id: "fixture-document", title: "Fiktiver Beleg", created_at: "2026-01-01", version_count: 1,
    latest_version: { id: "fixture-version", number: 1, filename: "fixture.pdf", page_count: 1, index_status: "ready" },
  }] }));
  await page.goto(lanOrigin);
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  expect(await page.evaluate(() => window.isSecureContext)).toBe(false);
  expect(await page.evaluate(() => typeof crypto.randomUUID)).toBe("undefined");
  return { "X-Workspace-ID": workspace.id };
}

// Let in-flight LAN proxy responses finish before Playwright disposes their request context.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "wait" });
});

test.beforeEach(() => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
});

test("LAN HTTP chat shows the question, handles server errors and accepts follow-ups", async ({ page, baseURL }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await openLanWorkspace(page, baseURL!, true);
  let requests = 0;
  await page.route("**/api/chat", async route => {
    requests++;
    if (requests === 1) return route.fulfill({ status: 503, json: { detail: "Test: Chat vorübergehend nicht erreichbar" } });
    await route.fulfill({ json: {
      conversation_id: null, answer: "Fiktive Antwort", citations: [], warnings: [], message_id: `answer-${requests}`,
    } });
  });
  const question = page.getByLabel("Frage an deine Dokumente");
  const send = page.getByRole("button", { name: "Frage senden" });
  await question.fill("Meine erste Frage");
  await send.click();
  await expect(page.locator(".chat-alert")).toContainText("vorübergehend nicht erreichbar");
  await expect(question).toHaveValue("Meine erste Frage");
  await expect(send).toBeEnabled();
  await expect(page.getByRole("button", { name: "Gespräche", exact: true })).toBeEnabled();
  await send.click();
  await expect(page.locator(".user-message")).toHaveText("Meine erste Frage");
  await expect(page.locator(".answer-text")).toHaveCount(1);
  await question.fill("Meine zweite Frage");
  await send.click();
  await expect(page.locator(".user-message")).toHaveText(["Meine erste Frage", "Meine zweite Frage"]);
  await expect(page.locator(".answer-text")).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Gespräche", exact: true })).toBeEnabled();
  expect(requests).toBe(3);
  expect(errors).toEqual([]);
});

test("a local chat preparation error restores the question and releases busy state", async ({ page, baseURL }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await openLanWorkspace(page, baseURL!, true);
  await page.evaluate(() => {
    const original = crypto.getRandomValues.bind(crypto);
    crypto.getRandomValues = () => {
      crypto.getRandomValues = original;
      throw new Error("Test: Zufallsquelle vorübergehend nicht verfügbar");
    };
  });
  let requests = 0;
  await page.route("**/api/chat", async route => {
    requests++;
    await route.fulfill({ json: {
      conversation_id: null, answer: "Erneuter Versuch erfolgreich", citations: [], warnings: [], message_id: "answer",
    } });
  });
  const question = page.getByLabel("Frage an deine Dokumente");
  const send = page.getByRole("button", { name: "Frage senden" });
  await question.fill("Frage nach lokalem Fehler");
  await send.click();
  await expect(page.locator(".chat-alert")).toBeVisible();
  await expect(question).toHaveValue("Frage nach lokalem Fehler");
  await expect(send).toBeEnabled();
  await expect(page.getByRole("button", { name: "Gespräche", exact: true })).toBeEnabled();
  expect(requests).toBe(0);
  await send.click();
  await expect(page.locator(".answer-text")).toHaveText("Erneuter Versuch erfolgreich");
  expect(requests).toBe(1);
  expect(errors).toEqual([]);
});

test("LAN HTTP uploads and OCR refresh submit valid independent request IDs", async ({ page, baseURL }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const headers = await openLanWorkspace(page, baseURL!);
  const pdf = execFileSync("../.venv/bin/python", ["-c", "import pymupdf,sys; d=pymupdf.open(); d.new_page().insert_text((60,90), 'Fiktiver Beleg fuer den HTTP-Test.'); sys.stdout.buffer.write(d.tobytes()); d.close()"]);
  await page.route("**/title-suggestion", route => route.fulfill({ json: {
    title: "HTTP-Test", fields: { sender: "Testwerke", designation: "Beleg", document_date: "2026" },
  } }));
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles({ name: "http-test.pdf", mimeType: "application/pdf", buffer: pdf });
  await page.evaluate(() => {
    const original = crypto.getRandomValues.bind(crypto);
    crypto.getRandomValues = () => {
      crypto.getRandomValues = original;
      throw new Error("Test: Upload konnte nicht vorbereitet werden");
    };
  });
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await expect(page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true })).toBeEnabled();
  const uploadResponse = page.waitForResponse(response => response.url().endsWith("/api/upload-jobs") && response.request().method() === "POST");
  await page.getByRole("dialog").getByRole("button", { name: "Hochladen", exact: true }).click();
  const uploaded = await uploadResponse;
  expect(uploaded.ok()).toBeTruthy();
  const uploadId = (await uploaded.json()).id;
  expect(uploadId).toMatch(uuidV4);
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible();
  await page.getByRole("button", { name: "Dokument speichern", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toHaveCount(0);
  const documents = await (await page.request.get("/api/documents", { headers })).json();
  expect(documents).toHaveLength(1);
  await page.getByRole("button", { name: "Dokumente", exact: true }).click();
  const ocrResponse = page.waitForResponse(response => response.url().endsWith("/ocr") && response.request().method() === "POST");
  await page.getByRole("button", { name: /: Texterkennung erneuern$/ }).click();
  const refreshed = await ocrResponse;
  expect(refreshed.ok()).toBeTruthy();
  const ocrId = refreshed.request().postDataJSON().request_id;
  expect(ocrId).toMatch(uuidV4);
  expect(ocrId).not.toBe(uploadId);
  await expect(page.getByRole("heading", { name: "Eingang und Aufträge" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Dokument öffnen", exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});
