import { test, expect, Page } from '@playwright/test';
import { createHmac } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const password = 'fictional-mfa-account-password';

function totp(secret: string) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  const bits = [...secret].map(value => alphabet.indexOf(value).toString(2).padStart(5, '0')).join('');
  const key = Buffer.from(bits.match(/.{8}/g)!.map(value => parseInt(value, 2)));
  const counter = Buffer.alloc(8); counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const digest = createHmac('sha1', key).update(counter).digest();
  const offset = digest[digest.length - 1] & 15;
  return ((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).toString().padStart(6, '0');
}

async function logout(page: Page, en: boolean) {
  await page.getByRole('button', { name: en ? 'User menu' : 'Benutzermenü', exact: true }).click();
  await page.getByRole('button', { name: en ? 'Sign out' : 'Abmelden', exact: true }).click();
  await page.getByRole('dialog', { name: en ? 'Sign out?' : 'Abmelden?', exact: true })
    .getByRole('button', { name: en ? 'Sign out' : 'Abmelden', exact: true }).click();
}

for (const language of ['de', 'en']) {
  test(`optional MFA enrollment, login, recovery, replacement and disable (${language})`, async ({ page }) => {
    const en = language === 'en';
    const status = await (await page.request.get('/api/auth/status')).json();
    await page.request.post(`/api/auth/${status.setup_required ? 'setup' : 'login'}`, {
      data: { email: 'owner@example.test', password: 'workspace-test-password' },
    });
    const workspace = (await (await page.request.get('/api/workspaces')).json())[0].id;
    const email = `mfa-${language}-${Date.now()}@example.test`;
    const invite = await (await page.request.post(`/api/workspaces/${workspace}/invites`, { data: { email } })).json();
    await page.request.post('/api/auth/logout');
    expect((await page.request.post('/api/invites/accept', { data: { token: invite.token, password } })).ok()).toBeTruthy();
    await page.addInitScript(lang => localStorage.setItem('raypage.language', lang), language);
    await page.goto('/');
    const title = en ? 'Two-factor authentication' : 'Zwei-Faktor-Authentifizierung';
    const dialog = page.getByRole('dialog', { name: title, exact: true });
    const open = async () => {
      await page.getByRole('button', { name: en ? 'User menu' : 'Benutzermenü', exact: true }).click();
      await page.getByRole('button', { name: title, exact: true }).click();
    };
    const signIn = async () => {
      await page.getByLabel(en ? 'Email address' : 'E-Mail-Adresse', { exact: true }).fill(email);
      await page.getByLabel(en ? 'Password' : 'Passwort', { exact: true }).fill(password);
      await page.getByRole('button', { name: en ? 'Sign in' : 'Anmelden', exact: true }).click();
    };
    await open();
    await expect(dialog.getByRole('status')).toContainText(en ? 'not enabled yet' : 'noch nicht aktiviert');
    await dialog.getByLabel(en ? 'Current password' : 'Aktuelles Passwort', { exact: true }).fill('incorrect');
    await dialog.getByRole('button', { name: en ? 'Set up authenticator' : 'Authenticator einrichten' }).click();
    await expect(dialog.getByRole('alert')).toContainText(en ? 'incorrect' : 'falsch');
    await dialog.getByLabel(en ? 'Current password' : 'Aktuelles Passwort', { exact: true }).fill(password);
    await dialog.getByRole('button', { name: en ? 'Set up authenticator' : 'Authenticator einrichten' }).click();
    const key = dialog.getByLabel(en ? 'Setup key' : 'Einrichtungsschlüssel');
    await expect(key).toBeVisible();
    await expect(dialog.getByRole('img')).toHaveAttribute('src', /^data:image\/svg\+xml;base64,/);
    await page.screenshot({ path: join(tmpdir(), `raypage-mfa-setup-${language}.png`), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(dialog.getByRole('img')).toBeVisible();
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
    await page.screenshot({ path: join(tmpdir(), `raypage-mfa-mobile-${language}.png`), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 1000 });
    const previousKey = await key.inputValue();
    await page.route('**/api/auth/mfa/enable', route => route.fulfill({ status: 409,
      json: { detail: 'Die MFA-Einrichtung ist abgelaufen. Bitte starte sie erneut.' } }));
    await dialog.getByLabel(en ? 'Authenticator code' : 'Authenticator-Code', { exact: true }).fill(totp(previousKey));
    await dialog.getByRole('button', { name: en ? 'Enable MFA' : 'MFA aktivieren', exact: true }).click();
    await expect(key).toHaveCount(0);
    await page.unroute('**/api/auth/mfa/enable');
    await dialog.getByRole('button', { name: en ? 'Set up authenticator' : 'Authenticator einrichten' }).click();
    await expect(key).toBeVisible();
    expect(await key.inputValue()).not.toBe(previousKey);
    const code = totp(await key.inputValue());
    await dialog.getByLabel(en ? 'Authenticator code' : 'Authenticator-Code', { exact: true }).fill(code);
    await dialog.getByRole('button', { name: en ? 'Enable MFA' : 'MFA aktivieren', exact: true }).click();
    await expect(dialog.locator('.mfa-recovery-codes li')).toHaveCount(10);
    const codes = await dialog.locator('.mfa-recovery-codes code').allTextContents();
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: en ? 'Download codes' : 'Codes herunterladen' }).click();
    const downloaded = await download;
    expect(downloaded.suggestedFilename()).toBe('raypage-recovery-codes.txt');
    expect(await readFile((await downloaded.path())!, 'utf8')).toContain(codes[0]);
    await dialog.getByRole('button', { name: en ? 'Codes saved — close' : 'Codes gesichert — schließen' }).click();
    await logout(page, en);
    await signIn();
    await expect(page.getByRole('heading', { name: en ? 'Confirm sign-in' : 'Anmeldung bestätigen' })).toBeVisible();
    expect((await (await page.request.get('/api/auth/status')).json()).user).toBeNull();
    await expect(page.getByRole('region', { name: 'Chat', exact: true })).toHaveCount(0);
    await page.getByLabel(en ? 'Authenticator code' : 'Authenticator-Code', { exact: true }).fill(code);
    await page.getByRole('button', { name: en ? 'Confirm sign-in' : 'Anmeldung bestätigen', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText(en ? 'already been used' : 'bereits verwendet');
    await page.getByRole('button', { name: en ? 'Use a recovery code' : 'Wiederherstellungscode verwenden' }).click();
    await page.getByLabel(en ? 'Recovery code' : 'Wiederherstellungscode', { exact: true }).fill(codes[0]);
    await page.getByRole('button', { name: en ? 'Confirm sign-in' : 'Anmeldung bestätigen', exact: true }).click();
    await expect(page.getByRole('region', { name: 'Chat', exact: true })).toBeVisible();
    await open();
    await expect(dialog).toContainText(en ? '9 recovery codes remaining.' : '9 Wiederherstellungscodes verbleiben.');
    await expect(dialog.getByLabel(en ? 'Setup key' : 'Einrichtungsschlüssel')).toHaveCount(0);
    await dialog.getByRole('button', { name: en ? 'New recovery codes' : 'Neue Wiederherstellungscodes' }).click();
    await dialog.getByLabel(en ? 'Current password' : 'Aktuelles Passwort', { exact: true }).fill(password);
    await dialog.getByLabel(en ? 'Security code or recovery code' : 'Sicherheitscode oder Wiederherstellungscode').fill(codes[1]);
    await dialog.getByRole('button', { name: en ? 'Replace codes' : 'Codes erneuern' }).click();
    await expect(dialog.locator('.mfa-recovery-codes li')).toHaveCount(10);
    const replacement = await dialog.locator('.mfa-recovery-codes code').allTextContents();
    expect(replacement).not.toEqual(codes);
    await dialog.getByRole('button', { name: en ? 'Codes saved — close' : 'Codes gesichert — schließen' }).click();
    await open();
    await dialog.getByRole('button', { name: en ? 'Disable MFA' : 'MFA deaktivieren', exact: true }).click();
    await dialog.getByLabel(en ? 'Current password' : 'Aktuelles Passwort', { exact: true }).fill(password);
    const factor = dialog.getByLabel(en ? 'Security code or recovery code' : 'Sicherheitscode oder Wiederherstellungscode');
    await factor.fill(codes[2]);
    await dialog.getByRole('button', { name: en ? 'Disable MFA' : 'MFA deaktivieren', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText(en ? 'invalid' : 'ungültig');
    await factor.fill(replacement[0]);
    await dialog.getByRole('button', { name: en ? 'Disable MFA' : 'MFA deaktivieren', exact: true }).click();
    await expect(dialog.getByRole('status')).toContainText(en ? 'has been disabled' : 'wurde deaktiviert');
    await expect(dialog.locator('form')).toHaveCount(0);
    const done = dialog.locator('.confirmation-actions').getByRole('button', { name: en ? 'Close' : 'Schließen', exact: true });
    await expect(done).toBeFocused();
    await done.click();
    await open();
    await expect(dialog.getByRole('status')).toContainText(en ? 'not enabled yet' : 'noch nicht aktiviert');
    await expect(dialog.getByLabel(en ? 'Current password' : 'Aktuelles Passwort', { exact: true })).toHaveValue('');
    await dialog.locator('.modal-header').getByRole('button', { name: en ? 'Close' : 'Schließen', exact: true }).click();
    await logout(page, en);
    await signIn();
    await expect(page.getByRole('region', { name: 'Chat', exact: true })).toBeVisible();
    await logout(page, en);
    await page.request.post('/api/auth/login', { data: { email: 'owner@example.test', password: 'workspace-test-password' } });
    await page.reload();
    await page.getByRole('button', { name: en ? 'User menu' : 'Benutzermenü', exact: true }).click();
    await page.getByRole('button', { name: en ? /^Settings/ : /^Einstellungen/ }).click();
    await page.getByRole('button', { name: en ? 'Administration log' : 'Verwaltungsprotokoll', exact: true }).click();
    const auditRows = page.locator('.admin-events li').filter({ hasText: email });
    for (const label of en ? ['MFA enabled', 'MFA disabled', 'MFA recovery codes replaced']
      : ['MFA aktiviert', 'MFA deaktiviert', 'MFA-Wiederherstellungscodes erneuert']) {
      await expect(auditRows.getByText(label, { exact: true })).toHaveCount(1);
    }
  });
}

test('invitation requires enrollment before opening the archive', async ({page}) => {
  const status = await (await page.request.get('/api/auth/status')).json();
  await page.request.post(`/api/auth/${status.setup_required ? 'setup' : 'login'}`, {
    data: { email: 'owner@example.test', password: 'workspace-test-password' },
  });
  const workspace = (await (await page.request.get('/api/workspaces')).json())[0].id;
  const invite = await (await page.request.post(`/api/workspaces/${workspace}/invites`, {
    data: {email: `required-${Date.now()}@example.test`, require_mfa: true},
  })).json();
  await page.request.post('/api/auth/logout');
  await page.addInitScript(() => localStorage.setItem('raypage.language', 'de'));
  await page.goto('/#invite=' + invite.token);
  await page.getByLabel('Passwort für dein neues Konto').fill(password);
  await page.getByRole('button', {name:'Konto erstellen & beitreten'}).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  expect((await page.request.get('/api/documents')).status()).toBe(403);
  await dialog.getByLabel('Aktuelles Passwort').fill(password);
  await dialog.getByRole('button', {name:'Authenticator einrichten'}).click();
  const key = await dialog.getByLabel('Einrichtungsschlüssel').inputValue();
  await dialog.getByLabel('Authenticator-Code', {exact:true}).fill(totp(key));
  await dialog.getByRole('button', {name:'MFA aktivieren'}).click();
  await expect(dialog.locator('.mfa-recovery-codes li')).toHaveCount(10);
  await dialog.getByRole('button', {name:'Codes gesichert — schließen'}).click();
  await expect(page.getByRole('button', {name:'Benutzermenü',exact:true})).toBeVisible();
});
