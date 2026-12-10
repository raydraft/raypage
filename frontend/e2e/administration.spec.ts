import { test, expect, Page } from "@playwright/test";

async function openAudit(page: Page, en = false) {
  await page.getByRole('button', { name: en ? 'User menu' : 'Benutzermenü', exact: true }).click();
  await page.getByRole('button', { name: en ? 'Workspace audit log' : 'Workspace-Audit-Log', exact: true }).click();
}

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
    await guestPage.goto('/#settings');
    await expect(guestPage.getByRole('status')).toContainText('nur für Betreiber');
    await guestPage.getByRole('button', { name: 'Benutzermenü' }).click();
    await expect(guestPage.getByRole('button', { name: /^Einstellungen/ })).toHaveCount(0);
    expect((await guest.request.get('/api/admin/accounts')).status()).toBe(403);

    await page.goto('/');
    await page.getByRole('button', { name: 'Benutzermenü' }).click();
    await page.getByRole('button', { name: /^Einstellungen/ }).click();
    const dialog = page.getByRole('region', { name: 'Konten verwalten', exact: true });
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
    await expect(dialog.getByRole('status').filter({ hasText: /^Konto / })).toHaveText('Konto gesperrt');
    expect((await guest.request.get('/api/documents')).status()).toBe(401);
    await page.getByRole('button', { name: 'Verwaltungsprotokoll', exact: true }).click();
    await expect(page.locator('.admin-events')).toContainText('Konto gesperrt');
    await page.getByRole('button', { name: 'Konten verwalten', exact: true }).click();

    await dialog.getByRole('button', { name: `${email} entsperren`, exact: true }).click();
    await dialog.getByRole('button', { name: 'Abbrechen', exact: true }).click();
    expect((await guest.request.post('/api/auth/login', { data: { email, password } })).status()).toBe(401);
    await dialog.getByRole('button', { name: `${email} entsperren`, exact: true }).click();
    await dialog.getByLabel('Aktuelles Passwort', { exact: true }).fill(password);
    await dialog.getByLabel('Ich bestätige diese Kontoänderung.').check();
    await dialog.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(dialog.getByRole('status').filter({ hasText: /^Konto / })).toHaveText('Konto entsperrt');
    expect((await guest.request.get('/api/documents')).status()).toBe(401);
    expect((await guest.request.post('/api/auth/login', { data: { email, password } })).status()).toBe(200);
    await page.getByRole('button', { name: 'Zurück zum Archiv', exact: true }).click();

    await page.getByRole('button', { name: 'Benutzermenü' }).click();
    await page.getByLabel('Sprache', { exact: true }).selectOption('en');
    await page.getByRole('button', { name: /^Settings/ }).click();
    await page.getByRole('button', { name: 'Administration log', exact: true }).click();
    const english = page.getByRole('region', { name: 'Administration log', exact: true });
    await expect(english.getByRole('heading', { name: 'Administration log' })).toBeVisible();
    await expect(english.locator('.admin-events')).toContainText('Account enabled');
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.locator('.settings-page').evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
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
  await page.getByRole('button', { name: /^Einstellungen/ }).click();
  const dialog = page.getByRole('region', { name: 'Konten verwalten', exact: true });
  await dialog.getByRole('button', { name: 'Weitere laden', exact: true }).click();
  await dialog.getByRole('button', { name: 'member-100@example.test entsperren', exact: true }).click();
  const form = dialog.getByRole('form', { name: 'member-100@example.test entsperren' });
  await expect(form.getByLabel('Aktuelles Passwort', { exact: true })).toBeFocused();
  await expect(form).toContainText('Dieses Konto erhält beim Entsperren wieder seine Betreiberrechte.');
  await form.getByLabel('Aktuelles Passwort', { exact: true }).fill('workspace-test-password');
  await form.getByLabel('Ich bestätige diese Kontoänderung.').check();
  await form.getByRole('button', { name: 'Änderung bestätigen' }).click();
  await expect(dialog.getByRole('status').filter({ hasText: /^Konto / })).toHaveText('Konto entsperrt');
  await expect(dialog.getByRole('button', { name: 'member-100@example.test sperren', exact: true })).toBeVisible();
  await expect(dialog.locator('.member-list > li')).toHaveCount(101);
  expect(loads).toBe(2);
});

test('invitation actions appear in the audit page and filters ignore an older response', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  await page.goto('/');
  const dialog = page.locator('.workspace-dialog');
  const email = `audit-${Date.now()}@example.test`;
  await page.getByRole('button', { name: 'Workspaces verwalten' }).click();
  await expect(dialog.locator('.audit-log')).toHaveCount(0);
  await dialog.locator('summary').filter({ hasText: 'Mitglied einladen' }).click();
  await dialog.getByLabel('E-Mail des neuen Mitglieds').fill(email);
  await dialog.getByRole('button', { name: 'Einladungslink erstellen' }).click();
  await expect(dialog.locator('.pending-invites')).toContainText(email);
  await dialog.getByRole('button', { name: 'Schließen', exact: true }).click();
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
    await route.fulfill({ response }).catch(() => {});
  });
  const log = page.locator('.audit-log');
  try {
    await openAudit(page);
    await fetched;
    await log.getByLabel('Aktion', { exact: true }).selectOption('invitation.created');
    await expect(log.locator('.admin-events')).toContainText(email);
  } finally { release(); }
  await log.getByLabel('Aktion', { exact: true }).selectOption('');
  await page.getByRole('button', { name: 'Workspaces verwalten' }).click();
  await dialog.getByRole('button', { name: `Einladung für ${email} widerrufen`, exact: true }).click();
  await expect(dialog.getByRole('button', { name: `Einladung für ${email} widerrufen`, exact: true })).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Schließen', exact: true }).click();
  await expect(log.locator('.admin-events > li').first()).toContainText('Einladung widerrufen');
  await log.getByLabel('Aktion', { exact: true }).selectOption('invitation.revoked');
  await expect(log.locator('.admin-events > li').first()).toContainText('Einladung widerrufen');
  await expect(log.locator('.admin-events > li').first()).toContainText(email);
});

for (const language of ['de', 'en'] as const) {
  test(`workspace document audit filters, refresh, deletion and owner access (${language})`, async ({ page, browser }) => {
    const fs = await import('node:fs/promises');
    const password = 'workspace-test-password';
    const setup = (await (await page.request.get('/api/auth/status')).json()).setup_required;
    expect((await page.request.post(`/api/auth/${setup ? 'setup' : 'login'}`, {
      data: { email: 'owner@example.test', password },
    })).ok()).toBeTruthy();
    const workspace = await (await page.request.post('/api/workspaces', { data: { name: `Audit ${language}` } })).json();
    const headers = { 'X-Workspace-ID': workspace.id };
    const bytes = await fs.readFile('../assets/raypage-trennblatt.pdf');
    const uploaded = await page.request.post('/api/documents', { headers, multipart: {
      title: 'Fiktiver Audit-Beleg', file: { name: 'audit.pdf', mimeType: 'application/pdf', buffer: bytes },
    } });
    expect(uploaded.ok()).toBeTruthy();
    const document = (await uploaded.json()).document;
    await page.addInitScript(lang => localStorage.setItem('raypage.language', lang), language);
    await page.goto('/');
    const en = language === 'en';
    await page.getByRole('combobox', { name: en ? 'Switch workspace' : 'Workspace wechseln' }).selectOption(workspace.id);
    await openAudit(page, en);
    const log = page.locator('.audit-log');
    await expect(page.getByRole('heading', { name: en ? 'Workspace audit log' : 'Workspace-Audit-Log' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Chat', exact: true })).toHaveCount(0);
    await expect(page.locator('.viewer')).toHaveCount(0);
    await expect(page.locator('.app-header')).toBeVisible();
    await expect(log.locator('.admin-events > li')).toHaveCount(2);
    await expect(log.locator('.admin-events')).toContainText(en ? 'Workspace created' : 'Workspace angelegt');
    await expect(log).toContainText('Fiktiver Audit-Beleg');
    await expect(log).toContainText(en ? 'Document added' : 'Dokument hinzugefügt');
    await log.getByLabel(en ? 'Action' : 'Aktion', { exact: true }).selectOption('document.trashed');
    await expect(log).toContainText(en ? 'No events match these filters.' : 'Keine Ereignisse für diese Auswahl.');
    expect((await page.request.post(`/api/documents/${document.id}/trash`, { headers })).ok()).toBeTruthy();
    await log.getByRole('button', { name: en ? 'Refresh log' : 'Protokoll aktualisieren' }).click();
    await expect(log.locator('.admin-events > li')).toHaveCount(1);
    await expect(log).toContainText(en ? 'Document moved to trash' : 'Dokument in den Papierkorb verschoben');
    const today = await page.evaluate(() => {
      const date = new Date();
      return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
    });
    await log.getByLabel(en ? 'From' : 'Von', { exact: true }).fill(today);
    await log.getByLabel(en ? 'Through' : 'Bis einschließlich', { exact: true }).fill(today);
    await expect(log.locator('.admin-events > li')).toHaveCount(1);
    await log.getByLabel(en ? 'Through' : 'Bis einschließlich', { exact: true }).fill('2099-01-01');
    await log.getByLabel(en ? 'From' : 'Von', { exact: true }).fill('2099-01-01');
    await expect(log.locator('.admin-events > li')).toHaveCount(0);
    await log.getByRole('button', { name: en ? 'Reset filters' : 'Filter zurücksetzen' }).click();
    await expect(log.locator('.admin-events > li')).toHaveCount(3);
    expect((await page.request.delete(`/api/documents/${document.id}/permanent`, { headers,
      data: { confirm_title: 'Fiktiver Audit-Beleg' },
    })).ok()).toBeTruthy();
    await log.getByRole('button', { name: en ? 'Refresh log' : 'Protokoll aktualisieren' }).click();
    await expect(log.locator('.admin-events > li')).toHaveCount(5);
    await expect(log).not.toContainText('Fiktiver Audit-Beleg');
    await expect(log.locator('.admin-events > li').first()).toContainText(en ? 'Document permanently deleted' : 'Dokument endgültig gelöscht');
    await expect(log.locator('.admin-events > li').first()).toContainText(document.id);
    await page.screenshot({ path: `../.work/workspace-audit-page-${language}-desktop.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await log.scrollIntoViewIfNeeded();
    expect(await page.locator('.audit-page').evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBeTruthy();
    await page.screenshot({ path: `../.work/workspace-audit-${language}.png`, fullPage: true });

    const email = `audit-reader-${language}-${Date.now()}@example.test`;
    const invite = await (await page.request.post(`/api/workspaces/${workspace.id}/invites`, { data: { email } })).json();
    const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
    try {
      expect((await guest.request.post('/api/invites/accept', { data: { token: invite.token, password } })).ok()).toBeTruthy();
      expect((await guest.request.get(`/api/workspaces/${workspace.id}/events`)).status()).toBe(403);
      const guestPage = await guest.newPage();
      await guestPage.goto('/');
      await guestPage.getByRole('combobox', { name: 'Workspace wechseln' }).selectOption(workspace.id);
      await guestPage.getByRole('button', { name: 'Benutzermenü' }).click();
      await expect(guestPage.getByRole('button', { name: 'Workspace-Audit-Log', exact: true })).toHaveCount(0);
      await guestPage.goto('/#audit');
      await expect(guestPage.locator('.audit-log')).toHaveCount(0);
      await expect(guestPage.locator('.audit-page')).toContainText('nur für Eigentümer');
    } finally { await guest.close(); }
  });
}

test('audit pagination uses opaque cursors and recovers from an unsupported date', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  const cursor = 'a42569c8-759a-4f20-9b46-c171d79b7606';
  let loadedMore = false;
  await page.route('**/api/workspaces/*/events?*', async route => {
    const before = new URL(route.request().url()).searchParams.get('before');
    const event = { action: 'document.created', created_at: '2026-12-09T12:00:00Z', actor_kind: 'account',
      actor_email: 'owner@example.test', document_id: 'fictional-document', document_title: 'Audit fixture',
      changed_fields: [], version_number: 1, origin: 'upload' };
    if (before === cursor) {
      loadedMore = true;
      await route.fulfill({ json: { items: [{ ...event, id: 'older-event' }], next_cursor: null } });
    } else {
      expect(before).toBe('0');
      await route.fulfill({ json: { items: Array.from({ length: 100 }, (_, n) => ({ ...event, id: `event-${n}` })), next_cursor: cursor } });
    }
  });
  await page.goto('/');
  await openAudit(page);
  const log = page.locator('.audit-log');
  await expect(log.locator('.admin-events > li')).toHaveCount(100);
  await log.getByRole('button', { name: 'Weitere laden' }).click();
  await expect(log.locator('.admin-events > li')).toHaveCount(101);
  expect(loadedMore).toBeTruthy();
  await expect(log.getByRole('button', { name: 'Weitere laden' })).toHaveCount(0);
  await log.getByLabel('Von', { exact: true }).fill('10000-01-01');
  await expect(log.getByRole('alert')).toHaveText('Ungültiger Protokollzeitraum.');
  await expect(log.getByRole('button', { name: 'Protokoll aktualisieren' })).toBeEnabled();
  await log.getByRole('button', { name: 'Filter zurücksetzen' }).click();
  await expect(log.getByRole('alert')).toHaveCount(0);
  await expect(log.locator('.admin-events > li')).toHaveCount(100);
});


test('audit page follows header workspace, ignores stale data, and preserves chat draft on return', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  const first = await (await page.request.post('/api/workspaces', { data: { name: 'Audit workspace A' } })).json();
  const second = await (await page.request.post('/api/workspaces', { data: { name: 'Audit workspace B' } })).json();
  await page.request.post(`/api/workspaces/${first.id}/invites`, { data: { email: 'workspace-a@example.test' } });
  await page.request.post(`/api/workspaces/${second.id}/invites`, { data: { email: 'workspace-b@example.test' } });
  await page.goto('/');
  const switcher = page.getByRole('combobox', { name: 'Workspace wechseln' });
  await switcher.selectOption(first.id);
  await page.getByLabel('Frage an deine Dokumente').fill('Meine ungesendete Frage');
  await openAudit(page);
  await expect(page).toHaveURL(/#audit$/);
  await expect(page.locator('.audit-log')).toContainText('workspace-a@example.test');
  await page.goBack();
  await expect(page.getByLabel('Frage an deine Dokumente')).toHaveValue('Meine ungesendete Frage');
  await expect(page.getByLabel('Frage an deine Dokumente')).toBeFocused();
  await page.goForward();
  await expect(page.locator('.audit-log')).toContainText('workspace-a@example.test');
  await page.getByRole('button', { name: 'Zurück zum Archiv' }).click();
  await expect(page.getByLabel('Frage an deine Dokumente')).toHaveValue('Meine ungesendete Frage');

  let release!: () => void;
  let reached!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const fetched = new Promise<void>(resolve => { reached = resolve; });
  await page.route(`**/api/workspaces/${first.id}/events?*`, async route => {
    const response = await route.fetch(); reached(); await held;
    await route.fulfill({ response }).catch(() => {});
  });
  try {
    await openAudit(page);
    await fetched;
    await switcher.selectOption(second.id);
    await expect(switcher).toBeFocused();
    await expect(page.locator('.audit-workspace-name')).toHaveText('Audit workspace B');
    await expect(page.locator('.audit-log')).toContainText('workspace-b@example.test');
  } finally { release(); }
  await expect(page.locator('.audit-log')).not.toContainText('workspace-a@example.test');
  await page.reload();
  await expect(page.locator('.audit-workspace-name')).toHaveText('Audit workspace B');
  await expect(page.locator('.audit-log')).toContainText('workspace-b@example.test');
  await expect(page.getByRole('region', { name: 'Chat', exact: true })).toHaveCount(0);
});


test('audit return shows pending answers, dialog actions reopen the archive, and logout clears the route', async ({ page }) => {
  const fs = await import('node:fs/promises');
  await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
  const workspace = await (await page.request.post('/api/workspaces', { data: { name: 'Audit navigation' } })).json();
  const headers = { 'X-Workspace-ID': workspace.id };
  expect((await page.request.post('/api/documents', { headers, multipart: { title: 'Navigation fixture',
    file: { name: 'fixture.pdf', mimeType: 'application/pdf', buffer: await fs.readFile('../assets/raypage-trennblatt.pdf') },
  } })).ok()).toBeTruthy();
  await page.goto('/');
  await page.getByRole('combobox', { name: 'Workspace wechseln' }).selectOption(workspace.id);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/chat', async route => {
    await gate;
    await route.fulfill({ json: { conversation_id: null, answer: 'Die neue Antwort.', citations: [], warnings: [], message_id: 'audit-answer' } });
  });
  await page.getByLabel('Frage an deine Dokumente').fill(Array(80).fill('Eine lange fiktive Frage.').join('\n'));
  await page.getByRole('button', { name: 'Frage senden' }).click();
  const response = page.waitForResponse('**/api/chat');
  try {
    await openAudit(page);
    await expect(page.locator('.audit-page')).toBeVisible();
  } finally { release(); }
  await response;
  await expect(page.getByRole('button', { name: 'Gespräche', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Zurück zum Archiv' }).click();
  await expect(page.locator('.answer-text')).toContainText('Die neue Antwort.');
  await expect.poll(() => page.locator('.chat-scroll').evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeLessThan(3);
  await expect(page.getByLabel('Frage an deine Dokumente')).toBeFocused();

  await openAudit(page);
  await openAudit(page);
  await expect(page.getByRole('heading', { name: 'Workspace-Audit-Log' })).toBeFocused();
  await page.getByRole('button', { name: 'Dokumente', exact: true }).click();
  await page.goBack();
  await expect(page).toHaveURL(/#audit$/);
  await page.locator('.document-row').filter({ hasText: 'Navigation fixture' }).click();
  await expect(page.locator('.audit-page, .settings-page')).toHaveCount(0);
  await expect(page.locator('.pdf-page img')).toBeVisible();

  await openAudit(page);
  await page.getByRole('button', { name: 'Benutzermenü' }).click();
  await page.getByRole('button', { name: 'Abmelden', exact: true }).click();
  await page.getByRole('dialog', { name: 'Abmelden?', exact: true }).getByRole('button', { name: 'Abmelden', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Anmelden', exact: true })).toBeVisible();
  expect(new URL(page.url()).hash).toBe('');
});

for (const route of ['audit', 'settings']) for (const statusFails of [false, true]) {
  test(`session expiry clears the ${route} route before the next login (status failure: ${statusFails})`, async ({ page }) => {
    await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
    await page.goto('/#' + route);
    await expect(page.locator(route === 'audit' ? '.audit-log' : '.settings-page')).toBeVisible();
    if (statusFails) await page.route('**/api/auth/status', route => route.fulfill({ status: 503, json: { detail: 'Unavailable' } }));
    const checked = page.waitForResponse(response => response.url().endsWith('/api/auth/status') && response.status() === (statusFails ? 503 : 200));
    await page.request.post('/api/auth/logout');
    await page.evaluate(() => window.dispatchEvent(new Event('session-expired')));
    await checked;
    await expect(page.getByRole('button', { name: 'Anmelden', exact: true })).toBeVisible();
    expect(new URL(page.url()).hash).toBe('');
    await page.unroute('**/api/auth/status');
    await page.getByLabel('E-Mail-Adresse', { exact: true }).fill('owner@example.test');
    await page.getByLabel('Passwort', { exact: true }).fill('workspace-test-password');
    await page.getByRole('button', { name: 'Anmelden', exact: true }).click();
    await expect(page.getByRole('region', { name: 'Chat', exact: true })).toBeVisible();
    await expect(page.locator('.audit-page, .settings-page')).toHaveCount(0);
  });
}
