import { test, expect, Page, APIRequestContext } from "@playwright/test";

const original = "account-security-original-password";
const changed = "account-security-changed-password";
let email: string;

async function createAccount(request: APIRequestContext) {
  const status = await (await request.get('/api/auth/status')).json();
  await request.post(`/api/auth/${status.setup_required ? 'setup' : 'login'}`, {
    data: { email: 'owner@example.test', password: 'workspace-test-password' },
  });
  const ws = (await (await request.get('/api/workspaces')).json())[0].id;
  email = `security-${Date.now()}@example.test`;
  const invite = await (await request.post(`/api/workspaces/${ws}/invites`, { data: { email } })).json();
  await request.post('/api/auth/logout');
  expect((await request.post('/api/invites/accept', { data: { token: invite.token, password: original } })).ok()).toBeTruthy();
}

async function openSecurity(page: Page, action: string) {
  await page.getByRole('button', { name: 'Benutzermenü' }).click();
  await page.getByRole('button', { name: action, exact: true }).click();
  return page.getByRole('dialog', { name: action, exact: true });
}

test('a stale 401 waits for password rotation and validates the fresh session', async ({ page }) => {
  await createAccount(page.request);
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Benutzermenü' })).toBeVisible();
  let releasePassword!: () => void;
  let passwordReached!: () => void;
  const held = new Promise<void>(resolve => { releasePassword = resolve; });
  const reached = new Promise<void>(resolve => { passwordReached = resolve; });
  await page.route('**/api/auth/password', async route => {
    const response = await route.fetch();
    passwordReached();
    await held;
    await route.fulfill({ response });
  });
  const dialog = await openSecurity(page, 'Passwort ändern');
  await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill(original);
  await dialog.getByLabel('Neues Passwort', { exact: true }).fill(changed);
  await dialog.getByLabel('Neues Passwort wiederholen', { exact: true }).fill(changed);
  let statusRequests = 0;
  await page.route('**/api/auth/status', async route => { statusRequests++; await route.continue(); });
  try {
    await dialog.getByRole('button', { name: 'Passwort ändern', exact: true }).click();
    await reached;
    await page.evaluate(() => window.dispatchEvent(new Event('session-expired')));
    await expect(dialog).toBeVisible();
    expect(statusRequests).toBe(0);
  } finally { releasePassword(); }
  await expect(dialog.getByRole('status')).toHaveText('Dein Passwort wurde geändert.');
  await expect.poll(() => statusRequests).toBeGreaterThan(0);
  await expect(page.getByRole('button', { name: 'Benutzermenü' })).toBeVisible();
  await dialog.locator('.modal-header').getByRole('button', { name: 'Schließen', exact: true }).click();
  // A second expiry during an older status response must trigger another check.
  let releaseStatus!: () => void;
  let statusReached!: () => void;
  const heldStatus = new Promise<void>(resolve => { releaseStatus = resolve; });
  const statusRead = new Promise<void>(resolve => { statusReached = resolve; });
  let first = true;
  await page.route('**/api/upload-jobs', route => route.fulfill({ json: [] }));
  await page.route('**/api/auth/status', async route => {
    if (!first) { await route.continue(); return; }
    first = false;
    const response = await route.fetch();
    statusReached(); await heldStatus;
    await route.fulfill({ response });
  });
  try {
    await page.evaluate(() => window.dispatchEvent(new Event('session-expired')));
    await statusRead;
    await page.request.post('/api/auth/logout');
    await page.evaluate(() => window.dispatchEvent(new Event('session-expired')));
  } finally { releaseStatus(); }
  await expect(page.getByRole('button', { name: 'Anmelden', exact: true })).toBeVisible();
});

test('password change validates confirmation, handles wrong password, rotates sessions and supports English', async ({ page, browser }) => {
  await createAccount(page.request);
  const other = await browser.newContext();
  try {
    await other.request.post('http://127.0.0.1:8001/api/auth/login', { data: { email, password: original } });
    await page.goto('/');
    const dialog = await openSecurity(page, 'Passwort ändern');
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill('wrong-password');
    await dialog.getByLabel('Neues Passwort', { exact: true }).fill(changed);
    await dialog.getByLabel('Neues Passwort wiederholen').fill(original);
    await dialog.getByRole('button', { name: 'Passwort ändern', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('stimmen nicht überein');
    await dialog.getByLabel('Neues Passwort wiederholen').fill(changed);
    await dialog.getByRole('button', { name: 'Passwort ändern', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('aktuelle Passwort ist falsch');
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill(original);
    await dialog.getByRole('button', { name: 'Passwort ändern', exact: true }).click();
    await expect(dialog.getByRole('status')).toHaveText('Dein Passwort wurde geändert.');
    expect((await other.request.get('http://127.0.0.1:8001/api/documents')).status()).toBe(401);
    await dialog.getByRole('button', { name: 'Schließen', exact: true }).last().click();
    await page.reload();
    await page.getByRole('button', { name: 'Benutzermenü' }).click();
    await page.getByLabel('Sprache', { exact: true }).selectOption('en');
    await page.getByRole('button', { name: 'Change password', exact: true }).click();
    await expect(page.getByLabel('Current password', { exact: true })).toBeVisible();
    await page.keyboard.press('Escape');
    expect((await other.request.post('http://127.0.0.1:8001/api/auth/login', { data: { email, password: changed } })).ok()).toBeTruthy();
  } finally { await other.close(); }
});

test('revocation requires an explicit submit and preserves this session', async ({ page, browser }) => {
  await createAccount(page.request);
  const other = await browser.newContext();
  try {
    await other.request.post('http://127.0.0.1:8001/api/auth/login', { data: { email, password: original } });
    await page.goto('/');
    let dialog = await openSecurity(page, 'Andere Sitzungen abmelden');
    await dialog.getByRole('button', { name: 'Abbrechen' }).click();
    expect((await other.request.get('http://127.0.0.1:8001/api/documents')).status()).toBe(200);
    dialog = await openSecurity(page, 'Andere Sitzungen abmelden');
    await dialog.getByLabel('Aktuelles Passwort').fill(original);
    await dialog.getByRole('button', { name: 'Andere Sitzungen abmelden', exact: true }).click();
    await expect(dialog.getByRole('status')).toHaveText('Andere Sitzungen wurden abgemeldet.');
    expect((await other.request.get('http://127.0.0.1:8001/api/documents')).status()).toBe(401);
    expect((await page.request.get('/api/documents')).status()).toBe(200);
  } finally { await other.close(); }
});

test('forgot password explains missing mail and shows generic delivery confirmation', async ({ page }) => {
  await createAccount(page.request);
  await page.request.post('/api/auth/logout');
  await page.goto('/');
  await page.route('**/api/auth/recovery-options', route => route.fulfill({ json: { email_available: false } }));
  await page.getByRole('button', { name: 'Passwort vergessen?' }).click();
  let dialog = page.getByRole('dialog', { name: 'Passwort vergessen?' });
  await expect(dialog).toContainText('Wende dich an den Betreiber');
  await expect(dialog.getByRole('button', { name: 'Reset-Link anfordern' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.route('**/api/auth/recovery-options', route => route.fulfill({ json: { email_available: true } }));
  await page.route('**/api/auth/password-reset/request', route => route.fulfill({ status: 202, json: { ok: true } }));
  await page.getByRole('button', { name: 'Passwort vergessen?' }).click();
  dialog = page.getByRole('dialog', { name: 'Passwort vergessen?' });
  await dialog.getByLabel('E-Mail-Adresse').fill('fictional@example.test');
  await dialog.getByRole('button', { name: 'Reset-Link anfordern' }).click();
  await expect(dialog.getByRole('status')).toContainText('Falls ein Konto');
});

test('reset form removes token from URL, preserves it on retry and prevents duplicate submission', async ({ page }) => {
  let requests = 0;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/auth/password-reset/complete', async route => {
    expect(route.request().postDataJSON().token).toBe('fictional-reset-token-for-browser');
    requests++;
    if (requests === 1) return route.fulfill({ status: 400, json: { detail: 'Der Reset-Link ist ungültig oder abgelaufen.' } });
    await gate;
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto('/#reset=fictional-reset-token-for-browser');
  await expect(page).toHaveURL('http://127.0.0.1:8001/');
  await page.getByLabel('Neues Passwort', { exact: true }).fill(changed);
  await page.getByLabel('Neues Passwort wiederholen').fill(changed);
  const submit = page.getByRole('button', { name: 'Passwort zurücksetzen', exact: true });
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('ungültig oder abgelaufen');
  await submit.click();
  await expect(submit).toBeDisabled();
  await submit.evaluate(element => (element as HTMLButtonElement).click());
  expect(requests).toBe(2);
  release();
  await expect(page.getByRole('status')).toContainText('Dein Passwort wurde zurückgesetzt');
  await page.getByRole('button', { name: 'Zur Anmeldung' }).click();
  await expect(page.getByRole('button', { name: 'Anmelden', exact: true })).toBeVisible();
});
