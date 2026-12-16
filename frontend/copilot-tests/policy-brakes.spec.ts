import { expect, test } from '@playwright/test';
import { mockApi, mockIntegrations } from './fixtures';

// The brake caps used to be editable only in the removed classic workspace. They live in the Copilot's policy panel now,
// and saving the panel must never reset them to the defaults.
const RULES = { actions: ['replace'], limit_minor: 3000, undo_minutes: 10, daily_count: 12, daily_total_minor: 25000, customer_daily_count: 2, undo_pause_threshold: 4, hourly_count: 6 };

test('the policy panel edits the brakes, keeps the caps on every save and shows why it paused', async ({ page }) => {
  await mockApi(page);
  await mockIntegrations(page, { manager: true });
  const saves: any[] = [];
  await page.route('**/api/approval-policy', async route => {
    if (route.request().method() === 'PUT' || route.request().method() === 'POST') {
      saves.push(route.request().postDataJSON());
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ json: {
      policy: { version: 3, mode: 'shadow', rules: RULES },
      shadow: { statistics: { reviewed: 18, agreed: 18, unsafe: 0, minimum_reviewed: 50 } },
      notices: [{ id: 'N1', kind: 'approval_policy_paused', details: { reason: 'rate_spike', version: 3 } }],
    } });
  });
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: /Approval policy/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('alert')).toContainText('automatic approvals came faster than usual');
  await expect(dialog.getByLabel('Approvals per day')).toHaveValue('12');
  await expect(dialog.getByLabel('Approvals per hour')).toHaveValue('6');
  // Saving only the limit still sends every cap as it is.
  await dialog.getByLabel('Undo window in minutes').fill('15');
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0].rules).toMatchObject({ ...RULES, undo_minutes: 15 });
  // Changing a brake sends the new value with the other caps as they are. (The panel reloads after a save, and the mock
  // serves the original rules again, so only the caps are asserted: the undo window depends on when the reload lands.)
  // The button reads "Saving…" until the save and the reload after it are both done.
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
  await expect(dialog.getByLabel('Undo window in minutes')).toHaveValue('10');
  await dialog.getByLabel('Approvals per hour').fill('7');
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect.poll(() => saves.length).toBe(2);
  const { undo_minutes: _ignored, ...caps } = RULES;
  expect(saves[1].rules).toMatchObject({ ...caps, hourly_count: 7 });
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
  await dialog.getByLabel('Approvals per day').fill('0');
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
});
