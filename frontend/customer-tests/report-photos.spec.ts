import { expect, test } from '@playwright/test';

// A 1x1 PNG. The server re-encodes it; here the API is mocked.
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64');

test('a customer attaches up to three photos to a report and sees server refusals', async ({ page }) => {
  const draft = { id: 'fixture-draft', phase: 'confirm', order_number: '#FR-10501', parcel_number: 1, claim_type: 'not_received' };
  const uploads: { kind: string; encoded: string }[] = [];
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille', role: 'customer', structured_intake: true } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [{ id: 'fixture-order', display_number: '#FR-10501', parcels: [] }] });
    if (path.endsWith('/intake')) return route.fulfill({ json: draft });
    if (path.endsWith('/photos')) {
      const body = route.request().postDataJSON();
      if (uploads.length === 3) return route.fulfill({ status: 422, json: { detail: 'You can attach at most 3 photos to a report.' } });
      uploads.push(body);
      return route.fulfill({ json: { id: 'IMG-' + uploads.length, kind: body.kind } });
    }
    if (path.endsWith('/notifications')) return route.fulfill({ json: { items: [], unread: 0 } });
    return route.fulfill({ json: { id: 'fixture-conversation', messages: [], cases: [], selected_order_id: null } });
  });
  await page.goto('/customer');
  await page.getByLabel('Customer username').fill('camille');
  await page.getByLabel('Password', { exact: true }).fill('fictional-photo-only');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.getByRole('button', { name: 'Open order #FR-10501' }).click();
  await page.getByRole('button', { name: 'Describe a delivery problem' }).click();
  await page.getByLabel('What happened to your delivery?').fill('My parcel never arrived.');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByText('Add photos (optional, up to 3)')).toBeVisible();

  const input = page.getByTestId('report-photo');
  await page.getByLabel('What the photo shows').selectOption('label');
  for (const n of [1, 2, 3]) {
    await input.setInputFiles({ name: `photo-${n}.png`, mimeType: 'image/png', buffer: png });
    await expect(page.getByRole('list', { name: 'Attached photos' }).getByRole('listitem')).toHaveCount(n);
  }
  expect(uploads.map(upload => upload.kind)).toEqual(['label', 'label', 'label']);
  expect(Buffer.from(uploads[0].encoded, 'base64').equals(png)).toBe(true);
  // The control closes after three photos.
  await expect(input).toBeDisabled();
});

test('a photo the server refuses shows its reason', async ({ page }) => {
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille', role: 'customer', structured_intake: true } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [{ id: 'fixture-order', display_number: '#FR-10501', parcels: [] }] });
    if (path.endsWith('/intake')) return route.fulfill({ json: { id: 'd', phase: 'confirm', claim_type: 'not_received' } });
    if (path.endsWith('/photos')) return route.fulfill({ status: 422, json: { detail: 'HEIC photos are not supported. Please share the photo as a JPEG.' } });
    if (path.endsWith('/notifications')) return route.fulfill({ json: { items: [], unread: 0 } });
    return route.fulfill({ json: { id: 'c', messages: [], cases: [], selected_order_id: null } });
  });
  await page.goto('/customer');
  await page.getByLabel('Customer username').fill('camille');
  await page.getByLabel('Password', { exact: true }).fill('fictional-photo-only');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.getByRole('button', { name: 'Open order #FR-10501' }).click();
  await page.getByRole('button', { name: 'Describe a delivery problem' }).click();
  await page.getByLabel('What happened to your delivery?').fill('Not here.');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await page.getByTestId('report-photo').setInputFiles({ name: 'IMG_1.heic', mimeType: 'image/heic', buffer: png });
  await expect(page.getByRole('alert')).toContainText('share the photo as a JPEG');
});
