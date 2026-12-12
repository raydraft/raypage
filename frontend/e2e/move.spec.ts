import { test, expect } from "@playwright/test";
import fs from "node:fs/promises";

test("owner moves single and several documents to another workspace", async ({ page }) => {
  test.skip(process.env.RAYPAGE_LIVE_TEST === "1", "Offline fixture test.");
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  const status = await (await page.request.get("/api/auth/status")).json();
  const signedIn = await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
  expect(signedIn.ok()).toBeTruthy();
  const source = await (await page.request.post("/api/workspaces", { data: { name: "Verschieben-Quelle" } })).json();
  const target = await (await page.request.post("/api/workspaces", { data: { name: "Verschieben-Ziel" } })).json();
  const bytes = await fs.readFile("../assets/raypage-trennblatt.pdf");
  const upload = async (workspace: string, title: string, suffix: string) => {
    const response = await page.request.post("/api/documents", { headers: { "X-Workspace-ID": workspace },
      multipart: { title, file: { name: "datei.pdf", mimeType: "application/pdf", buffer: Buffer.concat([bytes, Buffer.from(suffix)]) } } });
    expect(response.ok()).toBeTruthy();
  };
  await upload(source.id, "Lohn Januar", "\n% a\n");
  await upload(source.id, "Lohn Februar", "\n% b\n");
  await upload(source.id, "Stromrechnung", "\n% c\n");
  await upload(source.id, "Schon im Ziel", "\n% d\n");
  await upload(target.id, "Vorhanden", "\n% d\n");
  const titles = async (workspace: string) => (await (await page.request.get("/api/documents",
    { headers: { "X-Workspace-ID": workspace } })).json()).map((d: { title: string }) => d.title).sort();

  await page.goto("/");
  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(source.id);
  await expect(page.locator(".scope-pill")).toHaveText("4 Dokumente");
  await page.getByRole("button", { name: "Dokumente", exact: true }).click();

  // One document: its own action preselects it, but never the target.
  await page.getByRole("button", { name: "„Stromrechnung“ in einen anderen Workspace verschieben", exact: true }).click();
  const panel = page.getByRole("region", { name: "Dokumente verschieben" });
  await expect(panel).toContainText("1 Dokument ausgewählt");
  const confirm = panel.getByRole("button", { name: "Verschieben", exact: true });
  await expect(confirm).toBeDisabled();
  await panel.getByLabel("Ziel-Workspace").selectOption(target.id);
  await confirm.click();
  await expect(page.locator(".library-notice")).toContainText("1 Dokument nach „Verschieben-Ziel“ verschoben.");
  expect(await titles(source.id)).toEqual(["Lohn Februar", "Lohn Januar", "Schon im Ziel"]);

  // Several documents: search, select all matches, add one by hand; an identical file stays and is reported.
  await page.getByRole("button", { name: "Verschieben", exact: true }).click();
  await page.getByLabel("Dokumente suchen").fill("Lohn");
  await panel.getByRole("button", { name: "Alle Treffer auswählen", exact: true }).click();
  await expect(panel).toContainText("2 Dokumente ausgewählt");
  await page.getByLabel("Dokumente suchen").fill("");
  await page.getByRole("checkbox", { name: "„Schon im Ziel“ zum Verschieben auswählen" }).check();
  await expect(panel).toContainText("3 Dokumente ausgewählt");
  await panel.getByLabel("Ziel-Workspace").selectOption(target.id);
  await page.screenshot({ path: "../.work/move-desktop.png", fullPage: true });
  await confirm.click();
  await expect(page.locator(".library-notice")).toContainText("2 Dokumente nach „Verschieben-Ziel“ verschoben.");
  await expect(page.locator(".move-skipped")).toContainText("Schon im Ziel · im Ziel-Workspace schon vorhanden");
  expect(await titles(source.id)).toEqual(["Schon im Ziel"]);
  expect(await titles(target.id)).toEqual(["Lohn Februar", "Lohn Januar", "Stromrechnung", "Vorhanden"]);
  await page.getByRole("button", { name: "Schließen", exact: true }).click();
  await expect(page.locator(".scope-pill")).toHaveText("1 Dokument");

  await page.getByRole("combobox", { name: "Workspace wechseln" }).selectOption(target.id);
  await expect(page.locator(".scope-pill")).toHaveText("4 Dokumente");
  expect(errors).toEqual([]);
});
