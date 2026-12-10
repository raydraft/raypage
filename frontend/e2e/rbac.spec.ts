import { test, expect, Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';

const password = 'workspace-test-password';
async function ownerLogin(page: Page) {
  const setup = (await (await page.request.get('/api/auth/status')).json()).setup_required;
  expect((await page.request.post(`/api/auth/${setup ? 'setup' : 'login'}`, { data: { email: 'owner@example.test', password } })).ok()).toBeTruthy();
}

test('reader invitations, role management and workspace isolation through the UI', async ({ page, browser }) => {
  await ownerLogin(page);
  const shared = await (await page.request.post('/api/workspaces', { data: { name: 'RBAC shared archive' } })).json();
  const other = await (await page.request.post('/api/workspaces', { data: { name: 'RBAC separate archive' } })).json();
  expect((await page.request.post('/api/documents', { headers: { 'X-Workspace-ID': shared.id }, multipart: {
    title: 'RBAC fixture', file: { name: 'fixture.pdf', mimeType: 'application/pdf', buffer: await readFile('../assets/raypage-trennblatt.pdf') },
  } })).ok()).toBeTruthy();
  const email = `reader-${Date.now()}@example.test`;
  await page.goto('/');
  await page.getByLabel('Workspace wechseln').selectOption(shared.id);
  await page.getByRole('button', { name: 'Workspaces verwalten' }).click();
  const dialog = page.locator('.workspace-dialog');
  await dialog.locator('summary').filter({ hasText: 'Mitglied einladen' }).click();
  await dialog.getByLabel('E-Mail des neuen Mitglieds').fill(email);
  await dialog.getByLabel('Rolle für die Einladung').selectOption('viewer');
  await dialog.getByRole('button', { name: 'Einladungslink erstellen' }).click();
  const link = dialog.getByLabel('Einladungslink', { exact: true });
  await expect(link).toBeVisible();
  const token = decodeURIComponent(new URL(await link.inputValue()).hash.slice('#invite='.length));
  const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    const guestPage = await guest.newPage();
    await guestPage.goto('/#invite=' + encodeURIComponent(token));
    await expect(guestPage.locator('.workspace-help')).toContainText('Leser');
    const accepted = await (await guest.request.post('/api/invites/accept', { data: { token, password } })).json();
    await guestPage.goto('/');
    await guestPage.getByLabel('Workspace wechseln').selectOption(shared.id);
    await expect(guestPage.getByRole('button', { name: 'Hochladen', exact: true })).toHaveCount(0);
    await guestPage.getByRole('button', { name: 'Dokumente', exact: true }).click();
    await expect(guestPage.getByRole('button', { name: 'Hinzufügen', exact: true })).toHaveCount(0);
    await expect(guestPage.getByRole('button', { name: /Texterkennung erneuern/ })).toHaveCount(0);
    await expect(guestPage.getByRole('button', { name: /in Papierkorb verschieben/ })).toHaveCount(0);
    await guestPage.locator('.document-row').filter({ hasText: 'RBAC fixture' }).click();
    await expect(guestPage.getByRole('link', { name: 'Original öffnen' })).toBeVisible();
    await guestPage.locator('.version-toggle').click();
    await expect(guestPage.getByRole('button', { name: 'Neue Version', exact: true })).toHaveCount(0);
    const doc = (await (await guest.request.get('/api/documents', { headers: { 'X-Workspace-ID': shared.id } })).json())[0];
    let dismissed = false;
    await guestPage.route('**/api/upload-jobs', route => route.fulfill({ json: dismissed ? [] : [{
      id: 'fictional-reader-job', filename: 'reader-job.pdf', kind: 'upload', status: 'done', stage: 'done',
      page: 1, total_pages: 1, available: true, needs_review: true, is_new_document: true,
      result_document_id: doc.id, result_version_id: doc.latest_version.id,
    }] }));
    await guestPage.route('**/api/upload-jobs/fictional-reader-job', route => { dismissed = true; return route.fulfill({ json: { ok: true } }); });
    await guestPage.getByRole('button', { name: /^Eingang und Aufträge/ }).click();
    await expect(guestPage.locator('.job-status')).toHaveText('Abgeschlossen');
    await expect(guestPage.getByRole('button', { name: 'Prüfen & erfassen' })).toHaveCount(0);
    await expect(guestPage.getByRole('button', { name: /^Eingang und Aufträge/ })).not.toHaveAccessibleName(/zu prüfen/);
    await guestPage.getByRole('button', { name: 'reader-job.pdf: Auftrag ausblenden' }).click();
    await expect(guestPage.locator('.job-card')).toHaveCount(0);
    await guestPage.getByRole('button', { name: 'Minimieren' }).click();
    await guestPage.unroute('**/api/upload-jobs');


    await dialog.getByRole('button', { name: 'Schließen', exact: true }).click();
    await page.goto('/#settings/roles');
    await page.getByLabel('Workspace für Rollenverwaltung').selectOption(shared.id);
    await page.getByLabel('Workspace wechseln').selectOption(other.id);
    await expect(page.getByLabel('Workspace für Rollenverwaltung')).toHaveValue(shared.id);
    await page.getByRole('button', { name: `Rolle für ${email} ändern`, exact: true }).click();
    const form = page.getByRole('form', { name: 'Workspace-Rolle ändern' });
    await expect(form.getByLabel('Workspace-Rolle', { exact: true })).toBeFocused();
    await form.getByLabel('Workspace-Rolle', { exact: true }).selectOption('member');
    await expect(form.getByRole('button', { name: 'Rolle speichern' })).toBeDisabled();
    await form.getByLabel('Aktuelles Passwort').fill('incorrect');
    await expect(form.getByRole('checkbox')).toHaveCount(0);
    await form.getByRole('button', { name: 'Rolle speichern' }).click();
    await expect(form.getByRole('alert')).toContainText('Passwort ist falsch');
    await form.getByLabel('Aktuelles Passwort').fill(password);
    await form.getByRole('button', { name: 'Rolle speichern' }).click();
    await expect(form).toHaveCount(0);
    await expect(page.locator('.member-list li').filter({ hasText: email })).toContainText('Bearbeiter');
    await expect(guestPage.getByRole('button', { name: 'Hochladen', exact: true })).toBeVisible({ timeout: 20000 });
    expect((await guest.request.get('/api/documents', { headers: { 'X-Workspace-ID': other.id } })).status()).toBe(404);

    // Non-operator workspace owners can manage roles through the workspace dialog.
    expect((await page.request.put(`/api/workspaces/${shared.id}/members/${accepted.user.id}/role`, {
      data: { role: 'owner', confirmed: true, current_password: password },
    })).ok()).toBeTruthy();
    await guestPage.reload();
    await guestPage.getByRole('button', { name: 'Workspaces verwalten' }).click();
    await expect(guestPage.getByRole('button', { name: 'Rolle für owner@example.test ändern', exact: true })).toBeVisible();
    await guestPage.getByRole('button', { name: 'Schließen', exact: true }).click();
    await guestPage.getByRole('button', { name: 'Benutzermenü' }).click();
    await expect(guestPage.getByRole('button', { name: /^Einstellungen/ })).toHaveCount(0);

    await page.getByLabel('Workspace wechseln').selectOption(shared.id);
    await page.goto('/#audit');
    await page.getByLabel('Aktion', { exact: true }).selectOption('member.role_changed');
    await expect(page.locator('.admin-events')).toContainText('Leser → Bearbeiter');
    await page.goto('/#settings/roles');
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.locator('.settings-page').evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  } finally { await guest.close(); }
});

test('operator grants need confirmation, revoke existing sessions and do not grant archive access', async ({ page, browser }) => {
  await ownerLogin(page);
  const workspace = await (await page.request.post('/api/workspaces', { data: { name: 'Operator roles fixture' } })).json();
  const email = `operator-${Date.now()}@example.test`;
  const invite = await (await page.request.post(`/api/workspaces/${workspace.id}/invites`, { data: { email } })).json();
  const guest = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    const accepted = await (await guest.request.post('/api/invites/accept', { data: { token: invite.token, password } })).json();
    await page.request.delete(`/api/workspaces/${workspace.id}/members/${accepted.user.id}`);
    await page.goto('/#settings/accounts');
    await page.getByRole('button', { name: `${email} zum Betreiber machen`, exact: true }).click();
    await page.getByLabel('Aktuelles Passwort').fill(password);
    await expect(page.getByRole('checkbox')).toHaveCount(0);
    await page.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Betreiberrechte erteilt' })).toBeVisible();
    expect((await guest.request.get('/api/admin/accounts')).status()).toBe(401);
    expect((await guest.request.post('/api/auth/login', { data: { email, password } })).ok()).toBeTruthy();
    expect((await guest.request.get('/api/admin/accounts')).ok()).toBeTruthy();
    expect((await guest.request.get('/api/documents', { headers: { 'X-Workspace-ID': workspace.id } })).status()).toBe(404);
    await page.getByRole('button', { name: `Betreiberrechte für ${email} entziehen`, exact: true }).click();
    await page.getByLabel('Aktuelles Passwort').fill(password);
    await expect(page.getByRole('checkbox')).toHaveCount(0);
    await page.getByRole('button', { name: 'Änderung bestätigen' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Betreiberrechte entzogen' })).toBeVisible();
    expect((await guest.request.get('/api/admin/accounts')).status()).toBe(401);
  } finally { await guest.close(); }
});

test('operator manages roles in a foreign workspace without joining it', async ({ page, browser }) => {
  await ownerLogin(page);
  const seed = await (await page.request.post('/api/workspaces', { data: { name: 'Role setup' } })).json();
  const suffix = Date.now();
  const email = `foreign-owner-${suffix}@example.test`;
  const memberEmail = `foreign-reader-${suffix}@example.test`;
  const owner = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  const member = await browser.newContext({ baseURL: 'http://127.0.0.1:8001' });
  try {
    const invite = await (await page.request.post(`/api/workspaces/${seed.id}/invites`, { data: { email } })).json();
    expect((await owner.request.post('/api/invites/accept', { data: { token: invite.token, password } })).ok()).toBeTruthy();
    const foreign = await (await page.request.post('/api/admin/workspaces', { data: {
      name: 'Foreign roles archive', owner_email: email,
    } })).json();
    const memberInvite = await (await owner.request.post(`/api/workspaces/${foreign.id}/invites`, {
      data: { email: memberEmail, role: 'viewer' },
    })).json();
    expect((await member.request.post('/api/invites/accept', { data: { token: memberInvite.token, password } })).ok()).toBeTruthy();
    let lists = 0;
    await page.route('**/api/admin/workspace-roles', async route => {
      const response = await route.fetch();
      const workspaces = await response.json();
      // A reordered refresh must not change the initially selected workspace.
      const first = lists++ === 0 ? foreign.id : seed.id;
      workspaces.sort((a: { id: string }, b: { id: string }) => Number(b.id === first) - Number(a.id === first));
      await route.fulfill({ response, json: workspaces });
    });
    await page.goto('/#settings/roles');
    const picker = page.getByLabel('Workspace für Rollenverwaltung');
    await expect(picker.locator(`option[value="${foreign.id}"]`)).toHaveText(`Foreign roles archive · ${email}`);
    await expect(picker).toHaveValue(foreign.id);
    await page.getByLabel('Workspace wechseln').selectOption(seed.id);
    await expect(picker).toHaveValue(foreign.id);
    await expect(page.getByLabel('Workspace wechseln').locator(`option[value="${foreign.id}"]`)).toHaveCount(0);
    await page.getByRole('button', { name: `Rolle für ${memberEmail} ändern`, exact: true }).click();
    const form = page.getByRole('form', { name: 'Workspace-Rolle ändern' });
    await form.getByLabel('Workspace-Rolle', { exact: true }).selectOption('member');
    await form.getByLabel('Aktuelles Passwort').fill(password);
    await form.getByRole('button', { name: 'Rolle speichern' }).click();
    await expect(form).toHaveCount(0);
    await expect(page.locator('.member-list li').filter({ hasText: memberEmail })).toContainText('Bearbeiter');
    await expect(picker).toHaveValue(foreign.id);
    expect(lists).toBeGreaterThan(1);
    const events = await (await owner.request.get(`/api/workspaces/${foreign.id}/events?action=member.role_changed`)).json();
    expect(events.items[0]).toMatchObject({ previous_role: 'viewer', new_role: 'member' });
    for (const path of ['/api/documents', '/api/conversations']) {
      expect((await page.request.get(path, { headers: { 'X-Workspace-ID': foreign.id } })).status()).toBe(404);
    }
    await page.getByRole('button', { name: `Rolle für ${email} ändern`, exact: true }).click();
    await form.getByLabel('Workspace-Rolle', { exact: true }).selectOption('viewer');
    await form.getByLabel('Aktuelles Passwort').fill(password);
    await form.getByRole('button', { name: 'Rolle speichern' }).click();
    await expect(form.getByRole('alert')).toContainText('letzte Eigentümer');
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.locator('.settings-page').evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  } finally { await owner.close(); await member.close(); }
});
