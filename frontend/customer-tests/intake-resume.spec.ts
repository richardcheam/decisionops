import { expect, test } from '@playwright/test';

test('a customer can reopen a pending report after refreshing the page', async ({ page }) => {
  const draft = { id: 'fixture-draft', phase: 'clarify', question: 'What’s the tracking number?' };
  let submissions = 0;
  let restored = 0;
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille', role: 'customer', structured_intake: true } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [{ id: 'fixture-order', display_number: '#FR-10501', parcels: [] }] });
    if (path.endsWith('/intake')) {
      submissions++;
      return route.fulfill({ json: draft });
    }
    if (path.endsWith('/intake/fixture-draft')) {
      restored++;
      return route.fulfill({ json: draft });
    }
    if (path.endsWith('/notifications')) return route.fulfill({ json: { items: [], unread: 0 } });
    return route.fulfill({ json: { id: 'fixture-conversation', messages: [], cases: [], selected_order_id: null } });
  });

  async function open() {
    await page.getByLabel('Customer username').fill('camille');
    await page.getByLabel('Password', { exact: true }).fill('fictional-intake-only');
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await page.getByRole('button', { name: 'Open order #FR-10501' }).click();
    await page.getByRole('button', { name: 'Describe a delivery problem' }).click();
  }

  await page.goto('/customer');
  await open();
  await page.getByLabel('What happened to your delivery?').fill('My parcel never arrived.');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByLabel(draft.question)).toBeVisible();
  await page.reload();
  await open();
  await expect(page.getByLabel(draft.question)).toBeVisible();
  expect(submissions).toBe(1);
  expect(restored).toBe(1);
});
