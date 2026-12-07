import { test, expect, Page } from "@playwright/test";

async function login(page: Page) {
  const status = await (await page.request.get("/api/auth/status")).json();
  await page.request.post(`/api/auth/${status.setup_required ? "setup" : "login"}`, {
    data: { email: "owner@example.test", password: "workspace-test-password" },
  });
}

test("account icon opens a menu, language preserves drafts, logout requires confirmation", async ({ page }) => {
  await login(page);
  let logouts = 0;
  page.on("request", request => { if (request.url().endsWith("/api/auth/logout")) logouts++; });
  await page.goto("/");
  await page.getByRole("textbox", { name: "Frage an deine Dokumente" }).fill("Meine unveränderte Frage");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await expect(page.getByRole("dialog", { name: "Benutzerkonto", exact: true })).toBeVisible();
  expect(logouts).toBe(0);
  await page.getByLabel("Sprache", { exact: true }).selectOption("en");
  await expect(page.getByRole("textbox", { name: "Question about your documents" })).toHaveValue("Meine unveränderte Frage");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("dialog", { name: "Account", exact: true })).toBeVisible();
  await page.screenshot({ path: "../.work/account-menu-en-desktop.png", fullPage: true });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "User menu" })).toBeFocused();
  await expect(page.getByRole("dialog", { name: "Account", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  const confirmation = page.getByRole("dialog", { name: "Sign out?", exact: true });
  await expect(confirmation).toBeVisible();
  await expect(confirmation.getByRole("button", { name: "Cancel" })).toBeFocused();
  expect(logouts).toBe(0);
  await confirmation.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("textbox", { name: "Question about your documents" })).toHaveValue("Meine unveränderte Frage");
  await expect(page.getByRole("button", { name: "User menu" })).toBeFocused();
  await page.reload();
  await expect(page.getByRole("button", { name: "Documents", exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "User menu" }).click();
  await expect(page.getByLabel("Language", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const box = await page.getByRole("dialog", { name: "Account", exact: true }).boundingBox();
  expect(box && box.x >= 0 && box.x + box.width <= 390).toBeTruthy();
  await page.screenshot({ path: "../.work/account-menu-en-mobile.png", fullPage: true });
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  expect(logouts).toBe(0);
  await confirmation.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  expect(logouts).toBe(1);
  expect((await (await page.request.get("/api/auth/status")).json()).user).toBeNull();
});

test("failed logout keeps the session and confirmation open, with safe retry", async ({ page }) => {
  await login(page);
  let calls = 0;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/auth/logout", async route => {
    calls++;
    if (calls === 1) {
      await gate;
      return route.fulfill({ status: 503, json: { detail: "Die Anfrage ist fehlgeschlagen (503)." } });
    }
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: "Abmelden", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Abmelden?", exact: true });
  const confirm = dialog.getByRole("button", { name: "Abmelden", exact: true });
  await confirm.click();
  await expect(confirm).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await confirm.evaluate(element => (element as HTMLButtonElement).click());
  expect(calls).toBe(1);
  release();
  await expect(dialog.getByRole("alert")).toContainText("503");
  expect((await (await page.request.get("/api/auth/status")).json()).user).toBeTruthy();
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(page.getByRole("button", { name: "Anmelden", exact: true })).toBeVisible();
  expect(calls).toBe(2);
});

test("empty workspaces and invitation account switching also require logout confirmation", async ({ page }) => {
  await login(page);
  let logouts = 0;
  page.on("request", request => { if (request.url().endsWith("/api/auth/logout")) logouts++; });
  await page.route("**/api/workspaces", route => route.fulfill({ json: [] }));
  await page.goto("/");
  await expect(page.getByText("Du bist noch in keinem Workspace.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Quellcode", exact: true })).toHaveAttribute("href", "https://github.com/raydraft/raypage");
  await page.getByRole("button", { name: "Benutzermenü" }).click();
  await page.getByRole("button", { name: "Abmelden", exact: true }).click();
  await page.getByRole("dialog", { name: "Abmelden?", exact: true }).getByRole("button", { name: "Abbrechen" }).click();
  expect(logouts).toBe(0);
  await page.route("**/api/invites/inspect", route => route.fulfill({ json: {
    workspace_name: "Fiktive Einladung", email: "guest@example.test", expires_at: "2027-01-01",
  } }));
  await page.goto("/#invite=fictional-token");
  await expect(page.getByRole("link", { name: "Quellcode", exact: true })).toHaveAttribute("href", "https://github.com/raydraft/raypage");
  await page.getByRole("button", { name: "Konto wechseln" }).click();
  const dialog = page.getByRole("dialog", { name: "Abmelden?", exact: true });
  await expect(dialog).toBeVisible();
  expect(logouts).toBe(0);
  await dialog.getByRole("button", { name: "Abmelden", exact: true }).click();
  await expect(page.getByLabel("Passwort für dein neues Konto")).toBeVisible();
  expect(logouts).toBe(1);
  await expect(page).toHaveURL(/#invite=fictional-token$/);
});

test("language selection works before sign-in even when preference storage is blocked", async ({ page }) => {
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function(key, value) {
      if (key === "raypage.language") throw new DOMException("Unavailable", "SecurityError");
      return original.call(this, key, value);
    };
  });
  await page.goto("/");
  await page.getByLabel("Sprache", { exact: true }).selectOption("en");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByLabel("Email address")).toBeVisible();
  await page.getByLabel("Language", { exact: true }).selectOption("de");
  await expect(page.getByLabel("E-Mail-Adresse")).toBeVisible();
});
