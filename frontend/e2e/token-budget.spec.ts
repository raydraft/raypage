import { test, expect, Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';

const password = 'workspace-test-password';
async function setup(page: Page) {
  const first = (await (await page.request.get('/api/auth/status')).json()).setup_required;
  expect((await page.request.post(`/api/auth/${first ? 'setup' : 'login'}`, { data: { email: 'owner@example.test', password } })).ok()).toBeTruthy();
  const workspace = await (await page.request.post('/api/workspaces', { data: { name: 'Budget test archive' } })).json();
  expect((await page.request.post('/api/documents', { headers: { 'X-Workspace-ID': workspace.id }, multipart: {
    title: 'Budget fixture', file: { name: 'fixture.pdf', mimeType: 'application/pdf', buffer: await readFile('../assets/raypage-trennblatt.pdf') },
  } })).ok()).toBeTruthy();
  await page.goto('/');
  await page.getByLabel('Workspace wechseln').selectOption(workspace.id);
  return workspace;
}

async function openBudget(page: Page, workspaceId: string) {
  await page.locator(`[data-budget-workspace="${workspaceId}"]`).getByRole('button', { name: / bearbeiten$/ }).click();
}

test('operator manages budgets in settings with audit entry and chat block', async ({ page }) => {
  const workspace = await setup(page);
  await page.goto('/#settings/budgets');
  await openBudget(page, workspace.id);
  const panel = page.locator('.token-budget-settings');
  await expect(panel).toContainText('0 Tokens erfasst');
  await expect(panel).toContainText('Unbegrenzt');
  await panel.getByLabel('Monatliches Chat-Budget begrenzen').check();
  await panel.getByLabel('Tokens pro Monat').fill('1234');
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(panel.getByLabel('Tokens pro Monat')).toHaveValue('1234');
  await page.route(`**/api/admin/workspaces/${workspace.id}/token-budget`, route => route.fulfill({ status: 503, json: { detail: 'Temporary outage' } }));
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(panel.getByRole('button', { name: 'Budget speichern' })).toBeDisabled();
  await expect(panel.getByLabel('Tokens pro Monat')).toHaveValue('1234');
  await page.unroute(`**/api/admin/workspaces/${workspace.id}/token-budget`);
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(panel.getByRole('button', { name: 'Budget speichern' })).toBeEnabled();
  await panel.getByLabel('Tokens pro Monat').fill('0');
  await panel.getByRole('button', { name: 'Budget speichern' }).click();
  await expect(panel.getByRole('status')).toHaveText('Chat-Budget gespeichert.');
  await expect(page.locator(`[data-budget-workspace="${workspace.id}"] .budget-workspace-limit`)).toHaveText('Monatliches Budget0 Tokens');
  await page.route('**/api/admin/workspaces', route => route.fulfill({ status: 503, json: { detail: 'Temporary list outage' } }));
  await page.getByRole('button', { name: 'Aktualisieren', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Temporary list outage');
  await page.locator(`[data-budget-workspace="${workspace.id}"]`).getByRole('button', { name: / schließen$/ }).click();
  await expect(panel).toHaveCount(0);
  await page.unroute('**/api/admin/workspaces');
  await page.goto('/');
  await page.getByLabel('Frage an deine Dokumente').fill('Fictional question');
  await expect(page.locator('.composer-area .budget-notice')).toContainText('aufgebraucht');
  await expect(page.getByRole('button', { name: 'Frage senden' })).toBeDisabled();
  await page.reload();
  await expect(page.locator('.composer-area .budget-notice')).toContainText('aufgebraucht');
  await page.goto('/#audit');
  await page.getByLabel('Aktion', { exact: true }).selectOption('workspace.budget_changed');
  await expect(page.locator('.admin-events')).toContainText('Chat-Budget geändert');
  await expect(page.locator('.admin-events')).toContainText('Monatliches Budget');
  await page.goto('/');
  await page.goto('/#settings/budgets');
  await openBudget(page, workspace.id);
  await panel.getByLabel('Monatliches Chat-Budget begrenzen').uncheck();
  await panel.getByRole('button', { name: 'Budget speichern' }).click();
  await expect(panel).toContainText('Unbegrenzt');
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  expect(await page.locator('.settings-page').evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  await page.goto('/');
  await expect(page.locator('.composer-area .budget-notice')).toHaveCount(0);
  await page.getByLabel('Frage an deine Dokumente').fill('Fictional question');
  await expect(page.getByRole('button', { name: 'Frage senden' })).toBeEnabled();
  expect((await (await page.request.get(`/api/workspaces/${workspace.id}/token-budget`)).json()).monthly_limit).toBeNull();
});

test('readers see exact usage and limits but cannot edit them', async ({ page, browser }) => {
  const workspace = await setup(page);
  const invite = await (await page.request.post(`/api/workspaces/${workspace.id}/invites`, {
    data: { email: `budget-reader-${Date.now()}@example.test`, role: 'viewer' },
  })).json();
  const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    expect((await guest.request.post('/api/invites/accept', { data: { token: invite.token, password } })).ok()).toBeTruthy();
    const reader = await guest.newPage();
    let state = 'warning', fail = false, denied = false;
    await reader.route(`**/api/workspaces/${workspace.id}/token-budget`, route => denied
      ? route.fulfill({ status: 404, json: { detail: 'Nicht gefunden.' } }) : fail
      ? route.fulfill({ status: 503, json: { detail: 'Temporary outage' } })
      : route.fulfill({ json: { period: '2026-12', resets_at: '2027-01-01T00:00:00+01:00', limited: true,
        status: state, blocked: ['exhausted', 'unmetered'].includes(state), monthly_limit: 1000, total_tokens: 800, unreported_requests: 0 } }));
    await reader.goto('/');
    await reader.getByLabel('Workspace wechseln').selectOption(workspace.id);
    await reader.getByLabel('Frage an deine Dokumente').fill('Fictional question');
    const notice = reader.locator('.composer-area .budget-notice');
    await expect(notice).toContainText('fast aufgebraucht');
    await expect(reader.getByRole('button', { name: 'Frage senden' })).toBeEnabled();
    state = 'exhausted';
    await reader.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(notice).toContainText('Betreiber kontaktieren');
    await expect(reader.getByRole('button', { name: 'Frage senden' })).toBeDisabled();
    fail = true;
    await notice.getByRole('button', { name: 'Budgetstatus aktualisieren' }).click();
    await expect(notice).toContainText('konnte nicht aktualisiert');
    await expect(notice).toContainText('aufgebraucht');
    fail = false; state = 'unmetered';
    await notice.getByRole('button', { name: 'Budgetstatus aktualisieren' }).click();
    await expect(notice).toContainText('Tokenverbrauch ist unvollständig');
    state = 'available';
    await notice.getByRole('button', { name: 'Budgetstatus aktualisieren' }).click();
    await expect(reader.getByRole('button', { name: 'Frage senden' })).toBeEnabled();
    await reader.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await expect(reader.locator('.token-budget-settings')).toContainText('800 Tokens erfasst');
    await expect(reader.locator('.token-budget-settings')).toContainText('1.000');
    await expect(reader.getByRole('form', { name: 'Chat-Budget einstellen' })).toHaveCount(0);
    denied = true;
    await reader.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(reader.locator('.token-budget-settings').getByRole('alert')).toContainText('Nicht gefunden');
    await expect(reader.locator('.token-budget-settings .budget-summary')).toHaveCount(0);
  } finally { await guest.close(); }
});

test('operator manages a non-member workspace while its owner has read-only budget access', async ({ page, browser }) => {
  const shared = await setup(page);
  const invite = await (await page.request.post(`/api/workspaces/${shared.id}/invites`, {
    data: { email: `budget-owner-${Date.now()}@example.test`, role: 'member' },
  })).json();
  const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    expect((await guest.request.post('/api/invites/accept', { data: { token: invite.token, password } })).ok()).toBeTruthy();
    const privateWorkspace = await (await page.request.post('/api/admin/workspaces', { data: { name: 'Private budget workspace', owner_email: invite.email } })).json();
    await page.goto('/#settings/budgets');
    await openBudget(page, privateWorkspace.id);
    const panel = page.locator('.token-budget-settings');
    await panel.getByLabel('Monatliches Chat-Budget begrenzen').check();
    await panel.getByLabel('Tokens pro Monat').fill('4321');
    await panel.getByRole('button', { name: 'Budget speichern' }).click();
    await expect(panel.getByRole('status')).toHaveText('Chat-Budget gespeichert.');
    // The global budget list is independent of workspace membership/header.
    await page.getByLabel('Workspace wechseln').selectOption(shared.id);
    await expect(page.locator(`[data-budget-workspace="${privateWorkspace.id}"]`).getByRole('button', { name: / schließen$/ })).toHaveAttribute('aria-expanded', 'true');
    expect((await page.request.get('/api/documents', { headers: { 'X-Workspace-ID': privateWorkspace.id } })).status()).toBe(404);
    const ownerPage = await guest.newPage();
    await ownerPage.goto('/');
    await ownerPage.getByLabel('Workspace wechseln').selectOption(privateWorkspace.id);
    await ownerPage.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await expect(ownerPage.locator('.token-budget-settings')).toContainText('4.321');
    await expect(ownerPage.getByRole('form', { name: 'Chat-Budget einstellen' })).toHaveCount(0);
    expect((await guest.request.put(`/api/admin/workspaces/${privateWorkspace.id}/token-budget`, { data: { monthly_limit: 1 } })).status()).toBe(403);
    await ownerPage.locator('.workspace-dialog').getByRole('button', { name: 'Schließen', exact: true }).click();
    await ownerPage.goto('/#settings/budgets');
    await expect(ownerPage.getByRole('status')).toContainText('nur für Betreiber');
  } finally { await guest.close(); }
});

test('operator provisions personal archives with explicit budgets; invitees cannot create workspaces', async ({ page, browser }) => {
  const workspace = await setup(page);
  const email = `provision-reader-${Date.now()}@example.test`;
  const invite = await (await page.request.post(`/api/workspaces/${workspace.id}/invites`, { data: { email, role: 'viewer' } })).json();
  const context = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    const guest = await context.newPage();
    const accepted = await (await guest.request.post('/api/invites/accept', { data: { token: invite.token, password } })).json();
    expect((await (await guest.request.get('/api/workspaces')).json()).map((item: { id: string }) => item.id)).toEqual([workspace.id]);
    await guest.goto('/');
    await guest.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await expect(guest.getByRole('button', { name: 'Workspace anlegen', exact: true })).toHaveCount(0);
    expect((await guest.request.post('/api/workspaces', { data: { name: 'Bypass' } })).status()).toBe(403);
    await guest.getByRole('button', { name: 'Schließen', exact: true }).click();
    expect((await page.request.delete(`/api/workspaces/${workspace.id}/members/${accepted.user.id}`)).ok()).toBeTruthy();
    await guest.reload();
    await expect(guest.getByText('Du bist noch in keinem Workspace.')).toBeVisible();
    await expect(guest.getByRole('button', { name: 'Workspace anlegen', exact: true })).toHaveCount(0);

    await page.goto('/#settings/budgets');
    await expect(page.getByText('Standardbudget für persönliche Workspaces', { exact: true })).toHaveCount(0);
    let failAccounts = true;
    await page.route('**/api/admin/accounts?after=*', route => {
      const after = new URL(route.request().url()).searchParams.get('after');
      if (failAccounts && after !== '0') return route.fulfill({ status: 503, json: { detail: 'Temporary account list outage' } });
      return route.fulfill({ json: after === '0'
        ? { items: [{ id: accepted.user.id, email, disabled_at: null }], next_cursor: 101 }
        : { items: [{ id: 'disabled-fixture', email: 'disabled@example.test', disabled_at: '2026-12-01' }], next_cursor: null } });
    });
    await page.locator('summary').filter({ hasText: 'Workspace für ein Konto anlegen' }).click();
    const create = page.getByRole('form', { name: 'Workspace für ein Konto anlegen' });
    await expect(create.getByRole('alert')).toContainText('Temporary account list outage');
    await expect(create.locator('datalist option')).toHaveCount(0);
    await expect(create.getByLabel('E-Mail des Eigentümers')).toBeDisabled();
    await expect(create.getByRole('button', { name: 'Workspace anlegen', exact: true })).toBeDisabled();
    failAccounts = false;
    await create.getByRole('button', { name: 'Erneut versuchen' }).click();
    await expect(create.locator('datalist option')).toHaveCount(1);
    await expect(create.locator('datalist option')).toHaveAttribute('value', email);
    await create.getByLabel('Workspace-Typ').selectOption('personal');
    await expect(create.getByLabel('Monatliches Chat-Budget (Tokens)')).toHaveValue('');
    await expect(create).not.toContainText('Der persönliche Workspace erhält');
    await expect(create).not.toContainText('Nur der ausgewählte Eigentümer');
    await create.getByLabel('Monatliches Chat-Budget (Tokens)').fill('1234');
    await create.getByLabel('E-Mail des Eigentümers').fill('not-registered@example.test');
    await expect(create.getByRole('button', { name: 'Workspace anlegen', exact: true })).toBeDisabled();
    await expect(create).not.toContainText('Bitte wähle ein registriertes, aktives Konto aus den Vorschlägen.');
    await create.getByLabel('E-Mail des Eigentümers').fill('disabled@example.test');
    await expect(create.getByRole('button', { name: 'Workspace anlegen', exact: true })).toBeDisabled();
    await create.getByLabel('E-Mail des Eigentümers').fill(email.toUpperCase());
    await expect(create.getByRole('button', { name: 'Workspace anlegen', exact: true })).toBeEnabled();
    const submitted = page.waitForRequest(request => request.url().endsWith('/api/admin/workspaces') && request.method() === 'POST');
    await create.getByRole('button', { name: 'Workspace anlegen', exact: true }).click();
    const creationBody = (await submitted).postDataJSON();
    expect(creationBody.owner_email).toBe(email);
    expect(creationBody.monthly_limit).toBe(1234);
    await expect(page.getByText('Workspace angelegt.', { exact: true })).toBeVisible();
    await page.unroute('**/api/admin/accounts?after=*');
    await page.locator('summary').filter({ hasText: 'Workspace für ein Konto anlegen' }).click();
    await page.locator('summary').filter({ hasText: 'Workspace für ein Konto anlegen' }).click();
    await expect(create.locator(`datalist option[value="${email}"]`)).toHaveCount(1);
    const row = page.locator('.budget-workspace-entry').filter({ hasText: email });
    await expect(row.locator('.budget-workspace-limit')).toContainText('1.234');
    const personalId = await row.getAttribute('data-budget-workspace');
    expect((await page.request.get('/api/documents', { headers: { 'X-Workspace-ID': personalId! } })).status()).toBe(404);
    expect((await (await page.request.get(`/api/admin/workspaces/${personalId}/token-budget`)).json()).monthly_limit).toBe(1234);
    await guest.reload();
    await expect(guest.getByLabel('Workspace wechseln')).toHaveValue(personalId!);
    await guest.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await expect(guest.locator('.token-budget-settings')).toContainText('1.234');
    await expect(guest.getByRole('button', { name: 'Workspace anlegen', exact: true })).toHaveCount(0);
    await create.getByLabel('E-Mail des Eigentümers').fill(email);
    const creationBudget = create.getByLabel('Monatliches Chat-Budget (Tokens)');
    await creationBudget.fill('');
    await expect(creationBudget).toHaveAttribute('placeholder', 'Unlimitiert');
    const unlimited = page.waitForResponse(response => response.url().endsWith('/api/admin/workspaces') && response.request().method() === 'POST');
    await create.getByRole('button', { name: 'Workspace anlegen', exact: true }).click();
    const unlimitedResponse = await unlimited;
    expect(unlimitedResponse.request().postDataJSON().monthly_limit).toBeNull();
    expect((await unlimitedResponse.json()).monthly_limit).toBeNull();
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.locator('.settings-page').evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  } finally { await context.close(); }
});



test('self-provisioning refreshes the header workspace list immediately', async ({ page }) => {
  await setup(page);
  await page.goto('/#settings/budgets');
  await page.locator('summary').filter({ hasText: 'Workspace für ein Konto anlegen' }).click();
  const create = page.getByRole('form', { name: 'Workspace für ein Konto anlegen' });
  await create.getByLabel('E-Mail des Eigentümers').fill('owner@example.test');
  await create.getByLabel('Workspace-Name').fill('New operator archive');
  const submitted = page.waitForResponse(response => response.url().endsWith('/api/admin/workspaces') && response.request().method() === 'POST');
  await create.getByRole('button', { name: 'Workspace anlegen', exact: true }).click();
  const workspace = await (await submitted).json();
  await expect(page.getByLabel('Workspace wechseln').locator(`option[value="${workspace.id}"]`)).toHaveCount(1, { timeout: 2000 });
});
