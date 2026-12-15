import { test, expect } from "@playwright/test";

test("chat deletion requires confirmation, handles failure and clears the active chat", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  const ws = await (await page.request.post("/api/workspaces", { data: { name: "Chat löschen" } })).json();
  const headers = { "X-Workspace-ID": ws.id };
  const other = await (await page.request.post("/api/conversations", { headers })).json();
  const active = await (await page.request.post("/api/conversations", { headers })).json();
  // Only message display is simulated. Conversation creation/deletion use the real API and DB.
  await page.route(`**/api/conversations/${active.id}/messages`, route => route.fulfill({ json: [
    { id: "user", role: "user", content: "Fiktive Frage", citations: [] },
    { id: "assistant", role: "assistant", content: "Fiktive Antwort für den Löschtest.", citations: [] },
  ] }));
  let deletes = 0;
  page.on("request", request => { if (request.method() === "DELETE") deletes++; });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(ws.id);
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.locator(".conversation-row").first().click();
  await expect(page.locator(".answer-text")).toContainText("Fiktive Antwort für den Löschtest.");
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.getByRole("button", { name: /: Chat löschen$/ }).first().click();
  await expect(page.getByRole("alertdialog", { name: "Chat endgültig löschen?" })).toBeVisible();
  await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
  expect(deletes).toBe(0);
  expect((await (await page.request.get("/api/conversations", { headers })).json()).length).toBe(2);
  await page.getByRole("button", { name: /: Chat löschen$/ }).first().click();
  await page.screenshot({ path: "../.work/delete-chat-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/delete-chat-mobile.png", fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  const url = `**/api/conversations/${active.id}`;
  await page.route(url, route => route.fulfill({ status: 503, json: { detail: "Test: vorübergehend nicht erreichbar" } }));
  await page.getByRole("button", { name: "Chat endgültig löschen", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("vorübergehend nicht erreichbar");
  expect((await (await page.request.get("/api/conversations", { headers })).json()).length).toBe(2);
  await page.unroute(url);
  await page.getByRole("button", { name: "Chat endgültig löschen", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".answer-text")).toHaveCount(0);
  expect((await page.request.get(`/api/conversations/${active.id}/messages`, { headers })).status()).toBe(404);
  expect((await (await page.request.get("/api/conversations", { headers })).json()).map((c: { id: string }) => c.id)).toEqual([other.id]);
  await page.reload();
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await expect(page.locator(".conversation-row")).toHaveCount(1);
  expect(errors).toEqual([]);
});

async function loginForChat(page: import("@playwright/test").Page) {
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
}

test("chat saving defaults on and temporary follow-ups stay in tab memory", async ({ page }) => {
  await loginForChat(page);
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Temporärer Chat" } })).json();
  const requests: { save_chat: boolean; history?: { content: string }[]; question: string }[] = [];
  await page.route("**/api/documents", route => route.fulfill({ json: [{
    id: "fixture-document", title: "Fiktiver Beleg", created_at: "2026-01-01", version_count: 1,
    latest_version: { id: "fixture-version", number: 1, filename: "fixture.pdf", page_count: 1, index_status: "ready" },
  }] }));
  await page.route("**/api/chat", async route => {
    const request = route.request().postDataJSON(); requests.push(request);
    await route.fulfill({ json: { conversation_id: null, answer: "Fiktive temporäre Antwort\n\nUnbelegter Betrag\n\nFalsche Summe", citations: [], warnings: [], message_id: `fixture-${requests.length}`,
      checks: [{ status: "confirmed", reason: "supported" }, { status: "unconfirmed", reason: "numbers" }, { status: "incorrect", reason: "miscalculated" }],
      chat_usage: requests.length === 1 ? { input_tokens: 1200, output_tokens: 80, total_tokens: 1280 } : null,
    } });
  });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  const toggle = page.getByRole("checkbox", { name: "Chat speichern", exact: true });
  await expect(toggle).toBeChecked();
  await toggle.uncheck();
  await expect(page.locator(".composer-hint")).toContainText("speichert diesen Chat nicht");
  await page.getByLabel("Frage an deine Dokumente").fill("Erste temporäre Frage");
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toHaveCount(1);
  // Every paragraph stays visible. Colour is backed by text, hidden only for confirmed statements.
  await expect(page.locator(".answer-text p.confirmed")).toHaveText("Fiktive temporäre Antwort Die Quelle bestätigt diese Aussage.");
  await expect(page.locator(".answer-text p.confirmed .visually-hidden")).toHaveCount(1);
  await expect(page.locator(".answer-text p.unconfirmed .check-note")).toHaveText("Zahlen oder Daten stehen so nicht in der Quelle.");
  await expect(page.locator(".answer-text p.incorrect .check-note")).toHaveText("Die Berechnung ergibt einen anderen Wert.");
  await expect(page.locator(".answer-label")).toHaveText("Widerspruch zur Quelle gefunden");
  await expect(page.locator(".token-usage")).toHaveText("Chat-Tokens, letzte Antwort: 1.280 gesamt · 1.200 Eingabe · 80 Ausgabe");
  await expect(page.locator(".token-usage")).toHaveAttribute("title", /Ohne Suchvektoren/);
  await page.getByLabel("Frage an deine Dokumente").fill("Und davor?");
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toHaveCount(2);
  await expect(page.locator(".token-usage")).toHaveText("Chat-Tokens: keine Angaben verfügbar.");
  expect(requests[0].save_chat).toBe(false);
  expect(requests[0].history).toEqual([]);
  expect(requests[1].history?.map(item => item.content)).toEqual(["Erste temporäre Frage", "Fiktive temporäre Antwort\n\nUnbelegter Betrag\n\nFalsche Summe"]);
  expect((await (await page.request.get("/api/conversations", { headers: { "X-Workspace-ID": workspace.id } })).json())).toEqual([]);
  // Enabling storage starts fresh only after confirming loss of temporary context.
  await toggle.click();
  await expect(page.getByRole("dialog", { name: "Neues gespeichertes Gespräch starten?" })).toBeVisible();
  await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
  await expect(toggle).not.toBeChecked();
  await expect(page.locator(".answer-text")).toHaveCount(2);
  await toggle.click();
  await page.getByRole("button", { name: "Neues Gespräch starten", exact: true }).click();
  await expect(toggle).toBeChecked();
  await expect(page.locator(".answer-text")).toHaveCount(0);
  await expect(page.locator(".token-usage")).toHaveCount(0);
  expect(requests).toHaveLength(2);
  await page.getByLabel("Frage an deine Dokumente").fill("Neue gespeicherte Frage");
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toHaveCount(1);
  expect(requests[2].save_chat).toBe(true);
  expect(requests[2].history).toBeUndefined();
  await toggle.uncheck();
  await page.getByLabel("Frage an deine Dokumente").fill("Verlauf vor dem Neuladen");
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toHaveCount(1);
  await page.reload();
  await expect(toggle).toBeChecked();
  await expect(page.locator(".answer-text")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(toggle).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
});

test("bulk deletion confirms workspace scope and clears the active conversation", async ({ page }) => {
  await loginForChat(page);
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Sammellöschung" } })).json();
  const otherWorkspace = await (await page.request.post("/api/workspaces", { data: { name: "Erhalten" } })).json();
  const headers = { "X-Workspace-ID": workspace.id };
  const otherHeaders = { "X-Workspace-ID": otherWorkspace.id };
  await page.request.post("/api/conversations", { headers });
  const active = await (await page.request.post("/api/conversations", { headers })).json();
  await page.request.post("/api/conversations", { headers: otherHeaders });
  await page.route(`**/api/conversations/${active.id}/messages`, route => route.fulfill({ json: [
    { id: "fixture", role: "assistant", content: "Aktiver fiktiver Chat", citations: [] },
  ] }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(workspace.id);
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.locator(".conversation-row").first().click();
  await expect(page.locator(".answer-text")).toContainText("Aktiver fiktiver Chat");
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.getByRole("button", { name: "Alle eigenen Gespräche löschen", exact: true }).click();
  await expect(page.getByRole("alertdialog")).toContainText("in diesem Workspace");
  await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
  expect((await (await page.request.get("/api/conversations", { headers })).json())).toHaveLength(2);
  await page.getByRole("button", { name: "Alle eigenen Gespräche löschen", exact: true }).click();
  await page.route("**/api/conversations", route => route.request().method() === "DELETE"
    ? route.fulfill({ status: 503, json: { detail: "Fiktiver Löschfehler" } }) : route.continue());
  await page.getByRole("button", { name: "Alle endgültig löschen", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Fiktiver Löschfehler");
  expect((await (await page.request.get("/api/conversations", { headers })).json())).toHaveLength(2);
  await page.unroute("**/api/conversations");
  await page.getByRole("button", { name: "Alle endgültig löschen", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".answer-text")).toHaveCount(0);
  expect((await (await page.request.get("/api/conversations", { headers })).json())).toEqual([]);
  expect((await (await page.request.get("/api/conversations", { headers: otherHeaders })).json())).toHaveLength(1);
});
