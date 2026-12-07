import { test, expect } from "@playwright/test";
import fs from "node:fs/promises";

test("setup, real retrieval, sources, history, upload and persistent login", async ({
  page,
}) => {
  test.skip(
    process.env.RAYPAGE_LIVE_TEST !== "1",
    "Uses the real Hetzner API. Enable explicitly with RAYPAGE_LIVE_TEST=1.",
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Dein Archiv beginnt hier." }),
  ).toBeVisible();
  await page.screenshot({ path: "../.work/login.png", fullPage: true });
  await page.getByLabel("E-Mail-Adresse").fill("browser@example.test");
  await page
    .getByLabel("Passwort", { exact: true })
    .fill("browser-fixture-password");
  await page.getByRole("button", { name: "Konto erstellen" }).click();
  await expect(
    page.getByRole("heading", { name: "Chat", exact: true }),
  ).toBeVisible();
  // Seed the isolated live-test archive without exposing demo controls in the UI.
  const workspaceId = await page.getByRole("combobox", { name: "Workspace wechseln" }).inputValue();
  const seeded = await page.request.post("/api/demo", { headers: { "X-Workspace-ID": workspaceId } });
  expect(seeded.ok()).toBeTruthy();
  await page.reload();
  await page.getByLabel("Frage an deine Dokumente").fill("Wie hoch waren meine Stromkosten 2025?");
  await expect(page.locator(".scope-pill")).toHaveText("3 Dokumente", {
    timeout: 120_000,
  });
  await page.screenshot({
    path: "../.work/workspace-empty.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Frage senden" }).click();
  await expect(page.locator(".answer-text")).toContainText("1.198,60", {
    timeout: 120_000,
  });
  await expect(page.locator(".source-card").first()).toBeVisible();
  await page.locator(".source-card").first().click();
  await expect(page.locator(".pdf-page img")).toBeVisible();
  await expect(page.locator(".pdf-highlight").first()).toBeVisible();
  await page.waitForFunction(() =>
    Array.from(
      document.querySelectorAll<HTMLImageElement>(".pdf-page img"),
    ).every((i) => i.complete && i.naturalWidth > 0),
  );
  await page.screenshot({
    path: "../.work/workspace-answer.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Version 2", exact: true }).click();
  await expect(page.locator(".version-row")).toHaveCount(2);
  await page.locator(".version-row").last().click();
  await expect(
    page.getByRole("button", { name: "Version 1", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".pdf-highlight")).toHaveCount(0);
  await page.getByRole("button", { name: "Nächste Seite" }).click();
  await expect(page.locator(".page-navigation")).toContainText("Seite 2 von 3");
  await page.getByRole("button", { name: "Neue Version", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page
    .locator('input[type="file"]')
    .setInputFiles("../.work/fixtures/demo_strom_2025_v1.pdf");
  // Real upload is deliberately a byte-identical duplicate of v1, from deterministic fixtures.
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Hochladen", exact: true })
    .click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "bereits",
    { timeout: 120_000 },
  );
  await page.getByRole("button", { name: /Auftrag ausblenden/ }).click();
  await page.getByRole("button", { name: "Minimieren", exact: true }).click();
  await page.getByRole("button", { name: "Neue Version", exact: true }).click();
  const revised = Buffer.concat([
    await fs.readFile("../.work/fixtures/demo_strom_2025_v2_korrigiert.pdf"),
    Buffer.from("\n% revision 3 fixture\n"),
  ]);
  await page
    .locator('input[type="file"]')
    .setInputFiles({
      name: "strom_2025_v3.pdf",
      mimeType: "application/pdf",
      buffer: revised,
    });
  await page
    .getByLabel("Was hat sich geändert?")
    .fill("Zusatzfassung für den Browsertest");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Hochladen", exact: true })
    .click();
  await page.getByRole("button", { name: "Dokument öffnen", exact: true }).click({ timeout: 120_000 });
  await expect(page.getByRole("dialog")).toHaveCount(0, { timeout: 120_000 });
  await expect(page.locator(".version-row")).toHaveCount(3);
  await expect(page.locator(".source-card").first()).toContainText(
    "Frühere Fassung",
  );
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page
    .locator('input[type="file"]')
    .setInputFiles({
      name: "invalid.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("not a PDF"),
    });
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Hochladen", exact: true })
    .click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await page.getByRole("button", { name: "Minimieren", exact: true }).click();
  // Upload a fresh document through the UI rather than just the demo route.
  await page.getByRole("button", { name: "Hochladen", exact: true }).click();
  await page
    .locator('input[type="file"]')
    .setInputFiles("../.work/fixtures/demo_wasser_2025.pdf");
  await page.getByLabel("Dokumenttitel").fill("Wasser Upload-Test");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Hochladen", exact: true })
    .click();
  await expect(page.getByRole("heading", { name: "Dokumente erfassen" })).toBeVisible({ timeout: 120_000 });
  await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".scope-pill")).toHaveText("4 Dokumente");
  await page.getByRole("button", { name: "Benutzermenü", exact: true }).click();
  await page.getByRole("button", { name: "Abmelden", exact: true }).click();
  await page.getByRole("dialog", { name: "Abmelden?", exact: true }).getByRole("button", { name: "Abmelden", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Willkommen zurück." }),
  ).toBeVisible();
  await page.getByLabel("E-Mail-Adresse").fill("browser@example.test");
  await page
    .getByLabel("Passwort", { exact: true })
    .fill("browser-fixture-password");
  await page.getByRole("button", { name: "Anmelden", exact: true }).click();
  await page.getByRole("button", { name: "Gespräche", exact: true }).click();
  await page.locator(".conversation-row").first().click();
  await expect(page.locator(".answer-text")).toContainText("1.198,60");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.work/mobile-chat.png", fullPage: true });
  await page.locator(".source-card").first().click();
  await expect(page.locator(".viewer")).toBeVisible();
  await page.screenshot({
    path: "../.work/mobile-document.png",
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  expect(errors).toEqual([]);
  await fs.writeFile(
    "../.work/browser-result.json",
    JSON.stringify({ passed: true, consoleErrors: errors }),
  );
});
