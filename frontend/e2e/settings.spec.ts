import { test, expect } from '@playwright/test';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

test('operator settings keep the header, separate administration and preserve the archive draft', async ({ page }) => {
  const setup = (await (await page.request.get('/api/auth/status')).json()).setup_required;
  await page.request.post(`/api/auth/${setup ? 'setup' : 'login'}`, {
    data: { email: 'owner@example.test', password: 'workspace-test-password' },
  });
  await page.goto('/');
  const draft = page.getByPlaceholder('Frage stellen …');
  await draft.fill('Fictional draft kept while viewing settings');
  await page.getByRole('button', { name: 'Benutzermenü', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Konten verwalten', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: /^Einstellungen/ }).click();
  await expect(page.getByRole('heading', { name: 'Einstellungen', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Chat', exact: true })).toHaveCount(0);
  await expect(page.locator('.viewer')).toHaveCount(0);
  await expect(page.getByLabel('Workspace wechseln')).toBeVisible();
  const navigation = page.getByRole('navigation', { name: 'Einstellungsbereiche' });
  await navigation.getByRole('button', { name: 'Verwaltungsprotokoll', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Verwaltungsprotokoll' })).toBeVisible();
  await navigation.getByRole('button', { name: 'Updates', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Updates', exact: true })).toBeVisible();
  await expect(navigation.getByRole('button', { name: 'Updates', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('button', { name: 'Jetzt prüfen', exact: true })).toBeDisabled();
  await page.screenshot({ path: join(tmpdir(), 'raypage-settings-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.locator('.settings-page').evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  await page.screenshot({ path: join(tmpdir(), 'raypage-settings-mobile.png'), fullPage: true });
  await page.getByRole('link', { name: 'Raypage – Startseite' }).click();
  await expect(draft).toHaveValue('Fictional draft kept while viewing settings');
  await page.getByRole('button', { name: 'Benutzermenü', exact: true }).click();
  await page.getByRole('button', { name: 'Workspace-Audit-Log', exact: true }).click();
  const home = page.getByRole('link', { name: 'Raypage – Startseite' });
  await expect(home).toHaveAttribute('href', '/');
  await home.focus();
  await page.keyboard.press('Enter');
  await expect(draft).toHaveValue('Fictional draft kept while viewing settings');
  expect(new URL(page.url()).hash).toBe('');
  await page.goto('/#settings/updates');
  await page.reload();
  await expect(page.getByRole('region', { name: 'Updates', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Benutzermenü', exact: true }).click();
  await page.getByRole('button', { name: 'Abmelden', exact: true }).click();
  await page.getByRole('dialog', { name: 'Abmelden?', exact: true }).getByRole('button', { name: 'Abmelden', exact: true }).click();
  await expect(page).not.toHaveURL(/#settings/);
});

test('direct settings navigation refuses non-operators and does not request protected account data', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  await page.route('**/api/admin/status', route => route.fulfill({ json: { is_operator: false } }));
  let protectedRequests = 0;
  await page.route('**/api/admin/accounts*', route => { protectedRequests++; return route.abort(); });
  await page.goto('/#settings');
  await expect(page.getByRole('status')).toContainText('nur für Betreiber');
  await expect(page.getByRole('navigation', { name: 'Einstellungsbereiche' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Benutzermenü', exact: true }).click();
  await expect(page.getByRole('button', { name: /^Einstellungen/ })).toHaveCount(0);
  expect(protectedRequests).toBe(0);
});

test('workspace switches preserve instance-wide account confirmation and cold links load accounts once', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  const second = await (await page.request.post('/api/workspaces', { data: { name: 'Settings navigation fixture' } })).json();
  let loads = 0;
  await page.route('**/api/admin/accounts?*', route => {
    loads++;
    return route.fulfill({ json: { items: [{ id: 'fictional-target', email: 'target@example.test', disabled_at: null, is_operator: false }], next_cursor: null } });
  });
  let release!: () => void;
  let reached!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const fetched = new Promise<void>(resolve => { reached = resolve; });
  await page.route('**/api/workspaces', async route => {
    const response = await route.fetch(); reached(); await gate;
    await route.fulfill({ response });
  });
  await page.goto('/#settings');
  await fetched;
  try { await expect(page.locator('.settings-page')).toHaveCount(0); expect(loads).toBe(0); }
  finally { release(); }

  const accounts = page.getByRole('region', { name: 'Konten verwalten' });
  await accounts.getByRole('button', { name: 'target@example.test sperren' }).click();
  await accounts.getByLabel('Aktuelles Passwort').fill('fictional-confirmation-password');
  await page.getByLabel('Workspace wechseln').selectOption(second.id);
  await expect(accounts.getByLabel('Aktuelles Passwort')).toHaveValue('fictional-confirmation-password');
  expect(loads).toBe(1);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.locator('.settings-page').evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  await expect(accounts.getByRole('button', { name: 'Änderung bestätigen' })).toBeVisible();
});
