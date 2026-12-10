import { expect, test } from '@playwright/test';

test('the twelve-case sweep keeps creation separate from approval', async ({ browser }) => {
  test.skip(process.env.COMMERCE_SWEEP_BROWSER_TEST !== '1', 'Run with --sweep on the default seed.');
  test.setTimeout(150_000);
  const staff = await browser.newPage();
  try {
    await staff.goto('/staff/classic');
    await staff.getByLabel('Username', { exact: true }).fill(process.env.COMMERCE_STAFF_USERNAME!);
    await staff.getByLabel('Password', { exact: true }).fill(process.env.COMMERCE_STAFF_PASSWORD!);
    await staff.getByRole('button', { name: 'Sign in', exact: true }).click();
    await staff.getByLabel('Select all needing action').check();
    await staff.getByRole('button', { name: /Investigate 12 cases/ }).click();
    const board = staff.getByRole('region', { name: 'Batch investigation' });
    await expect(board.getByRole('status')).toHaveText('12 of 12 checks finished', { timeout: 100_000 });
    await expect(board).toContainText('4 ready');
    await expect(board).toContainText('5 needs a manager');
    const order = board.getByRole('listitem').filter({ hasText: '#FR-10501' });
    await order.getByRole('button', { name: 'Review', exact: true }).click();
    const selected = staff.getByRole('region', { name: 'Selected case' });
    await expect(selected.getByRole('heading', { name: '#FR-10501', exact: true })).toBeVisible();
    await selected.getByRole('button', { name: 'Approve replacement', exact: true }).click();
    await staff.getByRole('dialog').getByRole('button', { name: 'Confirm approval', exact: true }).click();
    await selected.getByRole('button', { name: 'Create replacement', exact: true }).click();
    await staff.getByRole('dialog').getByRole('button', { name: 'Confirm replacement', exact: true }).click();
    await expect(selected.getByRole('heading', { name: 'Replacement confirmed' })).toBeVisible({ timeout: 30_000 });
  } finally { await staff.close(); }
});
