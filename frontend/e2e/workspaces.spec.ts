import { test, expect } from "@playwright/test";
import fs from "node:fs/promises";

test("workspace creation, shared documents, invitations, isolation and removal", async ({ page, browser }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Separate from live inference tests.");
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  const setup = (await (await page.request.get("/api/auth/status")).json()).setup_required;
  await page.goto("/");
  await page.getByLabel("E-Mail-Adresse").fill("owner@example.test");
  await page.screenshot({ path: "../.work/raypage-login.png", fullPage: true });
  await page.getByLabel("Passwort", { exact: true }).fill("workspace-test-password");
  await page.getByRole("button", { name: setup ? "Konto erstellen" : "Anmelden", exact: true }).click();
  const switcher = page.getByRole("combobox", { name: "Workspace wechseln" });
  await expect(switcher).toContainText("Persönlicher Workspace");
  await page.screenshot({ path: "../.work/raypage-chat.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/raypage-chat-mobile.png", fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
  const personal = await switcher.inputValue();
  await page.getByRole("button", { name: "Workspaces verwalten" }).click();
  await page.locator("summary").filter({ hasText: "Neuen Workspace anlegen" }).click();
  await page.getByLabel("Workspace-Name").fill("Team Buchhaltung");
  await page.getByRole("button", { name: "Workspace anlegen", exact: true }).click();
  await expect(switcher).toContainText("Team Buchhaltung");
  const team = await switcher.inputValue();
  expect(team).not.toBe(personal);

  const bytes = await fs.readFile("../assets/raypage-trennblatt.pdf");
  const uploaded = await page.request.post("/api/documents", {
    headers: { "X-Workspace-ID": team },
    multipart: { title: "Gemeinsames Testblatt", file: { name: "testblatt.pdf", mimeType: "application/pdf", buffer: bytes } },
  });
  expect(uploaded.ok()).toBeTruthy();
  const document = (await uploaded.json()).document;
  const conversation = await (await page.request.post("/api/conversations", { headers: { "X-Workspace-ID": team } })).json();
  await page.reload();
  await expect(switcher).toHaveValue(team);
  await page.getByRole("button", { name: "Dokumente", exact: false }).first().click();
  await page.getByRole("button", { name: /Gemeinsames Testblatt.*Seiten?/ }).click();
  await expect(page.locator(".pdf-page img")).toBeVisible();
  await expect(page.getByRole("link", { name: "Original öffnen" })).toHaveAttribute("href", new RegExp(`workspace_id=${team}`));
  await switcher.selectOption(personal);
  await expect(page.getByRole("heading", { name: "Original und Belege" })).toBeVisible();
  await expect(page.locator(".scope-pill")).toContainText("0 Dokumente");
  await switcher.selectOption(team);
  await expect(page.locator(".scope-pill")).toContainText("1 Dokument");

  await page.getByRole("button", { name: "Workspaces verwalten" }).click();
  await page.locator("summary").filter({ hasText: "Mitglied einladen" }).click();
  await page.getByLabel("E-Mail des neuen Mitglieds").fill("member@example.test");
  await page.getByRole("button", { name: "Einladungslink erstellen" }).click();
  const linkField = page.getByRole("textbox", { name: "Einladungslink", exact: true });
  await expect(linkField).toHaveValue(/#invite=/);
  const inviteUrl = await linkField.inputValue();
  await page.screenshot({ path: "../.work/workspace-members.png", fullPage: true });
  await page.getByRole("button", { name: "Schließen", exact: true }).click();

  const guestContext = await browser.newContext();
  try {
    const guest = await guestContext.newPage();
    guest.on("pageerror", e => errors.push(e.message));
    await guest.goto(inviteUrl);
    await expect(guest.getByRole("heading", { name: "Team Buchhaltung", exact: true })).toBeVisible();
    await guest.getByLabel("Passwort für dein neues Konto").fill("member-test-password");
    await guest.getByRole("button", { name: "Konto erstellen & beitreten" }).click();
    await expect(guest.getByRole("combobox", { name: "Workspace wechseln" })).toHaveValue(team);
    await expect(guest.locator(".scope-pill")).toContainText("1 Dokument");
    const headers = { "X-Workspace-ID": team };
    expect((await guest.request.get(`/api/versions/${document.latest_version.id}/file?workspace_id=${team}`)).status()).toBe(200);
    expect((await guest.request.get("/api/documents", { headers: { "X-Workspace-ID": personal } })).status()).toBe(404);
    expect((await guest.request.get(`/api/conversations/${conversation.id}/messages`, { headers })).status()).toBe(404);
    const newVersion = await guest.request.post("/api/documents", {
      headers, multipart: { document_id: document.id, file: { name: "testblatt-v2.pdf", mimeType: "application/pdf", buffer: Buffer.concat([bytes, Buffer.from("\n% second test version\n")]) } },
    });
    expect(newVersion.ok()).toBeTruthy();
    expect((await newVersion.json()).version.number).toBe(2);
    await guest.getByRole("button", { name: "Workspaces verwalten" }).click();
    await expect(guest.getByText("owner@example.test", { exact: true })).toBeVisible();
    await expect(guest.getByRole("button", { name: "Einladungslink erstellen" })).toHaveCount(0);
    await guest.getByRole("button", { name: "Schließen", exact: true }).click();

    await page.getByRole("button", { name: "Workspaces verwalten" }).click();
    await page.getByRole("button", { name: "member@example.test entfernen", exact: true }).click();
    await page.getByRole("button", { name: "Mitglied entfernen", exact: true }).click();
    await expect(page.getByRole("button", { name: "member@example.test entfernen", exact: true })).toHaveCount(0);
    expect((await guest.request.get(`/api/versions/${document.latest_version.id}/file?workspace_id=${team}`)).status()).toBe(404);
    await guest.reload();
    await expect(guest.getByText("Du bist noch in keinem Workspace.")).toBeVisible();
    await expect(guest.getByRole("button", { name: "Workspace anlegen", exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "Schließen", exact: true }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(switcher).toBeVisible();
    await page.getByRole("button", { name: "Workspaces verwalten" }).click();
    await expect(page.getByRole("heading", { name: "Workspaces verwalten" })).toBeVisible();
    await page.screenshot({ path: "../.work/workspace-mobile.png", fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  } finally { await guestContext.close(); }
  expect(errors).toEqual([]);
});
