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
