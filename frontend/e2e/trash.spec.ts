import { test, expect } from "@playwright/test";
import fs from "node:fs/promises";

test("trash, restore all versions, source labels and confirmed permanent deletion", async ({ page, browser }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  const status = await (await page.request.get("/api/auth/status")).json();
  const signedIn = await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  expect(signedIn.ok()).toBeTruthy();
  const workspace = await (await page.request.post("/api/workspaces", { data: { name: "Papierkorb-Test" } })).json();
  const headers = { "X-Workspace-ID": workspace.id };
  const bytes = await fs.readFile("../assets/raypage-trennblatt.pdf");
  const uploaded = await page.request.post("/api/documents", { headers,
    multipart: { title: "Testrechnung", file: { name: "rechnung.pdf", mimeType: "application/pdf", buffer: bytes } },
  });
  expect(uploaded.ok()).toBeTruthy();
  const doc = (await uploaded.json()).document;
  const second = await page.request.post("/api/documents", { headers,
    multipart: { document_id: doc.id, file: { name: "rechnung-v2.pdf", mimeType: "application/pdf", buffer: Buffer.concat([bytes, Buffer.from("\n% second version\n")]) } },
  });
  expect(second.ok()).toBeTruthy();
  const secondVersion = (await second.json()).version;
  const conversation = await (await page.request.post("/api/conversations", { headers })).json();
  // Only the historic answer is synthetic; document lifecycle and permissions
  // use the actual backend. Backend tests separately verify stored citations.
  await page.route(`**/api/conversations/${conversation.id}/messages`, async route => {
    const active = await (await page.request.get("/api/documents", { headers })).json();
    const trash = await (await page.request.get("/api/documents?trashed=true", { headers })).json();
    const source_status = active.some((d: { id: string }) => d.id === doc.id) ? "active"
      : trash.some((d: { id: string }) => d.id === doc.id) ? "trashed" : "deleted";
    await route.fulfill({ json: [
      { id: "question", role: "user", content: "Was steht auf dem Blatt?", citations: [] },
      { id: "answer", role: "assistant", content: "Nach diesem Blatt beginnt ein neues Dokument. [1]", citations: [
        { id: 1, document_id: doc.id, version_id: secondVersion.id, title: "Testrechnung", version: 2, page: 1,
          quote: source_status === "deleted" ? "" : "Nach diesem Blatt beginnt ein neues Dokument.", boxes: [], is_latest: true, source_status },
      ] },
    ] });
  });
  await page.goto("/");
  const switcher = page.getByRole("combobox", { name: "Workspace wechseln" });
  await switcher.selectOption(workspace.id);
  await expect(page.locator(".scope-pill")).toHaveText("1 Dokument");
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.locator(".conversation-row").filter({ hasText: "Neue Unterhaltung" }).click();
  await expect(page.locator(".source-card")).toBeEnabled();
  await expect(page.locator(".pdf-page img")).toBeVisible();

  await page.getByRole("button", { name: "Dokumente", exact: true }).click();
  await page.getByRole("button", { name: "„Testrechnung“ in Papierkorb verschieben", exact: true }).click();
  await expect(page.getByRole("region", { name: "Löschen bestätigen" })).toContainText("2 Versionen");
  await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
  expect((await (await page.request.get("/api/documents", { headers })).json()).length).toBe(1);
  await page.getByRole("button", { name: "„Testrechnung“ in Papierkorb verschieben", exact: true }).click();
  await page.getByRole("button", { name: "In Papierkorb verschieben", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("in den Papierkorb verschoben");
  await page.getByRole("button", { name: /Papierkorb 1/ }).click();
  await expect(page.locator(".trash-document")).toContainText("2 Versionen");
  await page.screenshot({ path: "../.work/trash-desktop.png", fullPage: true });
  await page.getByRole("button", { name: "Schließen", exact: true }).click();
  await expect(page.locator(".source-card")).toBeDisabled();
  await expect(page.locator(".source-card")).toContainText("Dokument im Papierkorb");
  await expect(page.locator(".inline-citation")).toBeDisabled();
  await expect(page.getByRole("heading", { name: "Original und Belege" })).toBeVisible();
  expect((await page.request.get(`/api/versions/${secondVersion.id}/file`, { headers })).status()).toBe(404);

  // Members can restore, but cannot permanently delete.
  const invitation = await (await page.request.post(`/api/workspaces/${workspace.id}/invites`, {
    data: { email: "trash-member@example.test" },
  })).json();
  const memberContext = await browser.newContext();
  try {
    const member = await memberContext.newPage();
    await member.goto(new URL(`/#invite=${invitation.token}`, page.url()).href);
    await member.getByLabel("Passwort für dein neues Konto").fill("member-fixture-password");
    await member.getByRole("button", { name: "Konto erstellen & beitreten" }).click();
    await member.getByRole("button", { name: "Dokumente", exact: true }).click();
    await member.getByRole("button", { name: /Papierkorb 1/ }).click();
    await expect(member.getByRole("button", { name: "„Testrechnung“ endgültig löschen", exact: true })).toHaveCount(0);
    await member.getByRole("button", { name: "„Testrechnung“ wiederherstellen", exact: true }).click();
    await expect(member.getByRole("status")).toContainText("wiederhergestellt");
  } finally { await memberContext.close(); }

  await page.reload();
  await expect(page.locator(".scope-pill")).toHaveText("1 Dokument");
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.locator(".conversation-row").click();
  await expect(page.locator(".source-card")).toBeEnabled();
  await expect(page.locator(".pdf-page img")).toBeVisible();
  expect((await (await page.request.get(`/api/documents/${doc.id}/versions`, { headers })).json()).length).toBe(2);
  await page.getByRole("button", { name: "Dokumente", exact: true }).click();
  await page.getByRole("button", { name: "„Testrechnung“ in Papierkorb verschieben", exact: true }).click();
  await page.getByRole("button", { name: "In Papierkorb verschieben", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("in den Papierkorb verschoben");
  await page.getByRole("button", { name: /Papierkorb 1/ }).click();
  await page.getByRole("button", { name: "„Testrechnung“ endgültig löschen", exact: true }).click();
  const finalDelete = page.getByRole("button", { name: "Endgültig löschen", exact: true });
  await expect(finalDelete).toBeDisabled();
  await page.getByLabel("Dokumenttitel zur Bestätigung").fill("falscher Titel");
  await expect(finalDelete).toBeDisabled();
  await page.getByLabel("Dokumenttitel zur Bestätigung").fill("Testrechnung");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(finalDelete).toBeEnabled();
  await page.screenshot({ path: "../.work/trash-mobile.png", fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await finalDelete.click();
  await expect(page.getByRole("status")).toContainText("endgültig gelöscht");
  await expect(page.getByText("Der Papierkorb ist leer.")).toBeVisible();
  await page.getByRole("button", { name: "Schließen", exact: true }).click();
  await expect(page.locator(".source-card")).toContainText("Dokument gelöscht");
  await expect(page.locator(".source-card")).toBeDisabled();
  expect((await (await page.request.get("/api/documents?trashed=true", { headers })).json()).length).toBe(0);
  expect(errors).toEqual([]);
});
