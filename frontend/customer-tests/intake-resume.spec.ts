import { expect, test } from '@playwright/test';

for (const loseResponse of [false, true]) {
test(loseResponse ? 'a customer recovers a report when its first response is lost' :
  'a customer can reopen a pending report after refreshing the page', async ({ page }) => {
  const draft = { id: 'fixture-draft', phase: 'clarify', question: 'What’s the tracking number?' };
  let submissions = 0;
  let requestId = "";
  let restored = 0;
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille', role: 'customer', structured_intake: true } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [{ id: 'fixture-order', display_number: '#FR-10501', parcels: [] }] });
    if (path.endsWith('/intake')) {
      submissions++;
      requestId = route.request().postDataJSON().request_id;
      return loseResponse ? route.abort() : route.fulfill({ json: draft });
    }
    if (path.endsWith(loseResponse ? '/intake/requests/' + requestId : '/intake/fixture-draft')) {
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
  if (loseResponse) await expect(page.getByRole('alert')).toBeVisible();
  else await expect(page.getByLabel(draft.question)).toBeVisible();
  await page.reload();
  await open();
  await expect(page.getByLabel(draft.question)).toBeVisible();
  expect(submissions).toBe(1);
  expect(restored).toBe(1);
});
}

test('owned intake submits once through the PostgreSQL-backed API', async ({ page }) => {
  test.skip(process.env.COMMERCE_INTAKE_BROWSER !== '1', 'Requires an isolated intake fixture.');
  async function open() {
    await page.goto('/customer');
    await page.getByLabel('Customer username').fill('alex');
    await page.getByLabel('Password', { exact: true }).fill(process.env.COMMERCE_CUSTOMER_ALEX_PASSWORD!);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await page.getByRole('button', { name: 'Open order #FR-10510' }).click();
    await page.getByRole('button', { name: 'Describe a delivery problem' }).click();
  }
  await open();
  await page.getByLabel('What happened to your delivery?').fill('My parcel never arrived.');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  const question = page.getByRole('textbox', { name: /What’s the order number/ });
  await expect(question).toBeVisible();
  await open();
  await expect(question).toBeVisible();
  await question.fill('#FR-10510 parcel 1');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Submit report' })).toBeVisible();
  await page.getByRole('button', { name: 'Submit report' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Report received' })).toContainText('CASE-');
});
