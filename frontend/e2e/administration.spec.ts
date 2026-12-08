import { test, expect } from "@playwright/test";

test('operator disables and enables an account with confirmation and translated audit history', async ({ page, browser }) => {
  const password = 'workspace-test-password';
  const setup = (await (await page.request.get('/api/auth/status')).json()).setup_required;
  expect((await page.request.post(`/api/auth/${setup ? 'setup' : 'login'}`, {
    data: { email: 'owner@example.test', password },
  })).ok()).toBeTruthy();
  const workspace = (await (await page.request.get('/api/workspaces')).json())[0].id;
  const email = `admin-member-${Date.now()}@example.test`;
  const invitation = await (await page.request.post(`/api/workspaces/${workspace}/invites`, { data: { email } })).json();
  const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    expect((await guest.request.post('/api/invites/accept', { data: { token: invitation.token, password } })).ok()).toBeTruthy();
    const guestPage = await guest.newPage();
    await guestPage.goto('/');
    await guestPage.getByRole('button', { name: 'Benutzermenü' }).click();
    await expect(guestPage.getByRole('button', { name: 'Konten verwalten', exact: true })).toHaveCount(0);
    expect((await guest.request.get('/api/admin/accounts')).status()).toBe(403);

    await page.goto('/');
    await page.getByRole('button', { name: 'Benutzermenü' }).click();
    await page.getByRole('button', { name: 'Konten verwalten', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Konten verwalten', exact: true });
    await expect(dialog.getByRole('button', { name: 'owner@example.test sperren', exact: true })).toBeDisabled();
    await dialog.getByRole('button', { name: `${email} sperren`, exact: true }).click();
    await expect(dialog.getByRole('button', { name: 'Änderung bestätigen' })).toBeDisabled();
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill('incorrect-password');
    await dialog.getByLabel('Ich bestätige diese Kontoänderung.').check();
    await dialog.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(dialog.getByRole('alert')).toContainText('Das aktuelle Passwort ist falsch.');
    expect((await guest.request.get('/api/documents')).status()).toBe(200);
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill(password);
    await dialog.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(dialog.getByRole('status')).toHaveText('Konto gesperrt');
    expect((await guest.request.get('/api/documents')).status()).toBe(401);
    await expect(dialog.locator('.admin-events')).toContainText('Konto gesperrt');

    await dialog.getByRole('button', { name: `${email} entsperren`, exact: true }).click();
    await dialog.getByRole('button', { name: 'Abbrechen', exact: true }).click();
    expect((await guest.request.post('/api/auth/login', { data: { email, password } })).status()).toBe(401);
    await dialog.getByRole('button', { name: `${email} entsperren`, exact: true }).click();
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill(password);
    await dialog.getByLabel('Ich bestätige diese Kontoänderung.').check();
    await dialog.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(dialog.getByRole('status')).toHaveText('Konto entsperrt');
    expect((await guest.request.get('/api/documents')).status()).toBe(401);
    expect((await guest.request.post('/api/auth/login', { data: { email, password } })).status()).toBe(200);
    await dialog.getByRole('button', { name: 'Schließen', exact: true }).click();

    await page.getByRole('button', { name: 'Benutzermenü' }).click();
    await page.getByLabel('Sprache', { exact: true }).selectOption('en');
    await page.getByRole('button', { name: 'Manage accounts', exact: true }).click();
    const english = page.getByRole('dialog', { name: 'Manage accounts', exact: true });
    await expect(english.getByRole('heading', { name: 'Administration log' })).toBeVisible();
    await expect(english.locator('.admin-events')).toContainText('Account enabled');
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  } finally { await guest.close(); }
});

test('account confirmation receives focus, keeps later pages and shows operator restoration', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  const accounts = Array.from({ length: 101 }, (_, n) => ({ id: `fictional-${n}`, email: `member-${n}@example.test`,
    disabled_at: n === 100 ? '2026-01-01T00:00:00Z' : null, is_operator: n === 100 }));
  let loads = 0;
  await page.route('**/api/admin/accounts?*', route => {
    loads++;
    const after = new URL(route.request().url()).searchParams.get('after');
    return route.fulfill({ json: after === '100' ? { items: accounts.slice(100), next_cursor: null }
      : { items: accounts.slice(0, 100), next_cursor: 100 } });
  });
  await page.route('**/api/admin/accounts/fictional-100/state', route => route.fulfill({ json: {
    ok: true, changed: true, account: { ...accounts[100], disabled_at: null },
  } }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Benutzermenü' }).click();
  await page.getByRole('button', { name: 'Konten verwalten', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Konten verwalten', exact: true });
  await dialog.getByRole('button', { name: 'Weitere laden', exact: true }).click();
  await dialog.getByRole('button', { name: 'member-100@example.test entsperren', exact: true }).click();
  const form = dialog.getByRole('form', { name: 'member-100@example.test entsperren' });
  await expect(form.getByLabel('Aktuelles Passwort', { exact: true })).toBeFocused();
  await expect(form).toContainText('Dieses Konto erhält beim Entsperren wieder seine Betreiberrechte.');
  await form.getByLabel('Aktuelles Passwort', { exact: true }).fill('workspace-test-password');
  await form.getByLabel('Ich bestätige diese Kontoänderung.').check();
  await form.getByRole('button', { name: 'Änderung bestätigen' }).click();
  await expect(dialog.getByRole('status')).toHaveText('Konto entsperrt');
  await expect(dialog.getByRole('button', { name: 'member-100@example.test sperren', exact: true })).toBeVisible();
  await expect(dialog.locator('.member-list > li')).toHaveCount(101);
  expect(loads).toBe(2);
});

test('workspace invitation log refreshes after actions and ignores an older response', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  await page.goto('/');
  const dialog = page.locator('.workspace-dialog');
  let release!: () => void;
  let reached!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const fetched = new Promise<void>(resolve => { reached = resolve; });
  let delay = true;
  await page.route('**/api/workspaces/*/events?*', async route => {
    if (!delay) { await route.continue(); return; }
    delay = false;
    const response = await route.fetch();
    reached();
    await held;
    await route.fulfill({ response }).catch(() => {}); // The superseded request is intentionally aborted.
  });
  const email = `audit-${Date.now()}@example.test`;
  try {
    await page.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await fetched;
    await dialog.getByLabel('E-Mail des neuen Mitglieds').fill(email);
    await dialog.getByRole('button', { name: 'Einladungslink erstellen' }).click();
    await expect(dialog.locator('.admin-events')).toContainText(email);
  } finally { release(); }
  await expect(dialog.locator('.admin-events')).toContainText(email);
  await dialog.getByRole('button', { name: `Einladung für ${email} widerrufen`, exact: true }).click();
  await expect(dialog.locator('.admin-events > li').first()).toContainText('Einladung widerrufen');
  await expect(dialog.locator('.admin-events > li').first()).toContainText(email);
});
