import { expect, test, type Page } from '@playwright/test';
import { expectStableShot } from './stable-shot';
import { mockApi, mockIntegrations } from './fixtures';
import { layoutProblems } from './layout';

const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };

// Integrations lives in the account menu of the workspace header (managers only).
async function openIntegrations(page: Page) {
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByRole('menuitem', { name: 'Integrations' }).click();
}

async function open(page: Page, manager = true) {
  await mockApi(page);
  const calls = await mockIntegrations(page, { manager });
  await page.clock.setFixedTime(new Date('2026-12-09T10:00:00Z'));
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('button', { name: /Approval policy/ })).toBeVisible();
  return calls;
}

for (const [device, viewport] of Object.entries(VIEWPORTS)) {
  test.describe(device, () => {
    test.use({ viewport });

    test(`integrations panel (${device})`, async ({ page }) => {
      await open(page);
      await openIntegrations(page);
      const dialog = page.getByRole('dialog', { name: 'Integrations' });
      await expect(dialog.getByRole('list', { name: 'Agent keys' })).toContainText('Claude Code on my laptop');
      await expect(dialog.getByRole('list', { name: 'Agent keys' })).toContainText('revoked');
      await expect(dialog.getByRole('list', { name: 'Recent webhook deliveries' })).toContainText('proposal.ready');
      await expectStableShot(page, dialog, `integrations-${device}.png`);
      expect(await layoutProblems(page, 'dialog')).toEqual([]);
    });

    test(`a new key is shown once, with a config that contains it (${device})`, async ({ page }) => {
      await open(page);
      await openIntegrations(page);
      const dialog = page.getByRole('dialog', { name: 'Integrations' });
      await dialog.getByLabel('Agent key label').fill('Claude Desktop');
      await dialog.getByLabel('Allow investigate').first().check();
      await dialog.getByRole('button', { name: 'Issue key' }).click();
      const secret = dialog.getByTestId('secret');
      await expect(secret).toHaveText('dok_FICTIONAL_secret_shown_once_0000');
      await expect(dialog.getByText('Shown once.')).toBeVisible();
      await expect(dialog.locator('pre').first()).toContainText('Bearer dok_FICTIONAL_secret_shown_once_0000');
      await expect(dialog.getByRole('list', { name: 'Agent keys' })).toContainText('read + investigate');
      await expectStableShot(page, dialog, `integrations-new-key-${device}.png`);
      await dialog.getByRole('button', { name: 'I have saved it' }).click();
      await expect(secret).toHaveCount(0);
      // Reopened, the secret is gone and the config shows a placeholder.
      await dialog.getByRole('button', { name: 'Close' }).last().click();
      await openIntegrations(page);
      await expect(page.getByTestId('secret')).toHaveCount(0);
      await expect(page.getByRole('dialog', { name: 'Integrations' }).locator('pre').first()).toContainText('dok_PASTE_THE_KEY_HERE');
    });
  });
}

test('revoke, intake key, webhook settings and the auto-investigation switch', async ({ page }) => {
  const calls = await open(page);
  await openIntegrations(page);
  const dialog = page.getByRole('dialog', { name: 'Integrations' });
  await dialog.getByRole('button', { name: 'Revoke' }).first().click();
  await expect(dialog.getByRole('list', { name: 'Agent keys' }).locator('.cp-tag.red')).toHaveCount(2);
  await dialog.getByLabel('Intake key label').fill('Carrier feed');
  await dialog.getByRole('button', { name: 'Issue intake key' }).click();
  await expect(dialog.getByTestId('secret')).toHaveText('isk_FICTIONAL_signing_secret_0000');
  await dialog.getByRole('button', { name: 'I have saved it' }).click();
  // Auto-investigation is off until a manager switches it on, and says what it does.
  const auto = dialog.getByLabel('Start investigations from incoming reports');
  await expect(auto).not.toBeChecked();
  await auto.check();
  await expect(dialog.getByText('Off by default. When on,')).toBeVisible();
  await dialog.getByLabel('Webhook address').fill('http://insecure.example.invalid/hook');
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible();
  expect(calls).toContain('PUT /api/integrations/settings');
  expect(calls.filter(c => c.startsWith('POST /api/agent-keys/KEY-1a2b3c4d/revoke'))).toHaveLength(1);
});

test('staff never see the panel or its button, and the help answer says who can open it', async ({ page }) => {
  const calls = await open(page, false);
  await page.getByRole('button', { name: 'Account menu' }).click();
  await expect(page.getByRole('menuitem', { name: 'Integrations' })).toHaveCount(0);
  await page.getByLabel('Message the agent').fill('Staff: how do agent keys work?');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page.getByRole('region', { name: 'Agent keys for MCP clients' });
  await expect(card).toContainText('Only a manager can issue keys');
  await expect(card.getByRole('button', { name: 'Open Integrations' })).toHaveCount(0);
  await expect(card.getByRole('link', { name: /MCP clients guide/ })).toBeVisible();
  expect(calls).toEqual([]); // not one integrations request was made
});

test('a help card opens the panel for a manager, and an example sends its message', async ({ page }) => {
  await open(page);
  await page.getByLabel('Message the agent').fill('What can you do for me?');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page.getByRole('region', { name: 'What I can do' });
  await card.getByRole('button', { name: 'See what needs attention' }).click();
  await expect(page.getByRole('region', { name: 'Open exceptions' })).toBeVisible();
  await page.getByLabel('Message the agent').fill('How do agent keys work?');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page.getByRole('region', { name: 'Agent keys for MCP clients' }).getByRole('button', { name: 'Open Integrations' }).click();
  await expect(page.getByRole('dialog', { name: 'Integrations' })).toBeVisible();
});
