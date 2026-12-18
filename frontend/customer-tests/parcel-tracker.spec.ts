import { expect, test, type Page } from '@playwright/test';

const shipment = 'FIXTURE-PARCEL-LYON-TRACKING-10482';
const future = () => new Date(Date.now() + 2 * 86_400_000).toISOString();
const past = () => new Date(Date.now() - 86_400_000).toISOString();
const carrier = (status: string) => ({ status, event_at: past(), verified: true });

type CaseFixture = { status?: string; replacement_created?: boolean; shipped?: boolean };
async function openFixture(page: Page, parcel: Record<string, unknown>, report: boolean | CaseFixture = false) {
  const cases = report ? [{
    case_id: 'CASE-FIXTURE', order_id: 'LYON', shipment_id: shipment, status: 'in_review',
    text: 'Staff are checking the parcel.', replacement_created: false, shipped: false, ...(typeof report === 'object' ? report : {}),
  }] : [];
  const conversation = {
    id: 'tracking-customer-fixture', selected_order_id: 'LYON', selected_shipment_id: shipment,
    cases, messages: [] as { message: string; response: { intent: string; shipment_id: string; status: string; text: string } }[],
  };
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille Martin', store_id: 'shop', role: 'customer' } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [{ id: 'LYON', display_number: '#FR-10482', parcels: [{ shipment_id: shipment, ...parcel }] }] });
    return route.fulfill({ json: conversation });
  });
  await page.goto('/customer');
  await page.getByLabel('Customer username').fill('camille');
  await page.getByLabel('Password', { exact: true }).fill('fixture-only');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  return conversation;
}

const scenarios = [
  { name: 'shipped', parcel: () => ({ status: 'shipped', promised_at: future() }), state: 'progress', step: 'Shipped', summary: 'Shipped' },
  { name: 'on-track', parcel: () => ({ status: 'in_transit', promised_at: future() }), state: 'progress', step: 'In transit', summary: 'In transit' },
  { name: 'out-for-delivery', parcel: () => ({ status: 'out_for_delivery', promised_at: future() }), state: 'progress', step: 'Out for delivery', summary: 'Out for delivery' },
  { name: 'overdue', parcel: () => ({ status: 'in_transit', promised_at: past() }), state: 'warning', step: 'In transit', summary: 'In transit · 1 day late' },
  { name: 'conflict', parcel: () => ({ status: 'unknown', carrier_events: [carrier('delivered'), carrier('lost')] }), state: 'warning', step: 'Delivered', summary: 'Carriers disagree' },
  { name: 'lost', parcel: () => ({ status: 'lost', carrier_events: [carrier('lost')] }), state: 'lost', step: 'Marked lost', summary: 'Marked lost' },
  { name: 'delivered', parcel: () => ({ status: 'delivered', carrier_events: [carrier('delivered')] }), state: 'delivered', step: 'Delivered', summary: 'Delivered' },
  { name: 'unknown', parcel: () => ({ status: 'unknown' }), state: 'unknown', step: null, summary: 'Tracking update unavailable' },
];

for (const scenario of scenarios) {
  test('parcel tracker shows ' + scenario.name + ' in order details', async ({ page, context }, info) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.setViewportSize({ width: scenario.name === 'out-for-delivery' ? 390 : 1440, height: 900 });
    await openFixture(page, scenario.parcel(), scenario.name === 'lost');
    await page.getByRole('button', { name: 'Open order #FR-10482' }).click();
    const tracker = page.getByRole('region', { name: 'Parcel tracking' });
    const current = tracker.locator('[aria-current="step"]');
    await expect(tracker).toHaveAttribute('data-tone', scenario.state);
    await expect(tracker.locator('.parcel-tracker-summary')).toContainText(scenario.summary);
    await expect(tracker.getByRole('listitem')).toHaveCount(4);
    if (scenario.step) await expect(current).toHaveText(scenario.step);
    else await expect(current).toHaveCount(0);
    if (scenario.name === 'out-for-delivery') {
      await expect(current).toHaveCSS('font-size', '12px');
      await expect(current).toHaveText('Out for delivery');
    }
    if (scenario.name === 'delivered') {
      await expect(tracker).toHaveCSS('--parcel-fill', '100%');
    }
    if (scenario.name === 'lost') await expect(tracker.locator('[data-skipped]')).toHaveCount(2);
    if (scenario.name === 'on-track') {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await expect(tracker.locator('.parcel-tracker-track > span')).toHaveCSS('animation-name', 'none');
      await tracker.getByRole('button', { name: 'Copy parcel number' }).click();
      await expect(tracker.getByRole('status')).toHaveText('Copied');
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(shipment);
    }
    await tracker.screenshot({ path: info.outputPath(scenario.name + '.png'), animations: 'disabled' });
    if (scenario.name === 'lost') {
      await tracker.getByRole('button', { name: 'See case' }).click();
      await expect(page.getByRole('region', { name: 'Your case updates' })).toContainText('CASE-FIXTURE');
    }
  });
}

test('a tracking reply links back to the owned order', async ({ page }, info) => {
  const conversation = await openFixture(page, { status: 'in_transit', promised_at: future() });
  await page.route('**/customer-api/conversations/*/messages', route => {
    const response = { intent: 'delivery_status', shipment_id: shipment, status: 'in_transit',
      text: 'The carrier says your parcel is in transit.' };
    conversation.messages.push({ message: route.request().postDataJSON().message, response });
    return route.fulfill({ json: response });
  });
  await page.getByRole('button', { name: 'Ask assistant' }).click();
  const chat = page.getByTestId('customer-conversation');
  await chat.getByRole('textbox', { name: 'Your message' }).fill('Where is my parcel?');
  await chat.getByRole('textbox', { name: 'Your message' }).press('Enter');
  const tracker = chat.getByRole('region', { name: 'Parcel tracking' });
  await expect(tracker).toHaveAttribute('data-size', 'compact');
  await expect(tracker.locator('[aria-current="step"]')).toHaveText('In transit');
  await expect(tracker.locator('.parcel-tracker-info')).toHaveCount(0);
  await chat.screenshot({ path: info.outputPath('chat.png'), animations: 'disabled' });
  await tracker.getByRole('button', { name: 'Track parcel' }).click();
  await expect(page.getByRole('region', { name: 'Order details' })).toContainText('#FR-10482');
  await expect(chat).toBeHidden();
});

// A lost parcel that the shop has resolved keeps its "Marked lost" step, but the banner says what was done,
// from the same case record as the order's status tag.
const lostParcel = () => ({ status: 'lost', carrier_events: [carrier('lost')] });
const resolved = [
  { name: 'a replacement created', report: { status: 'replacement_created', replacement_created: true }, banner: 'A replacement is being prepared', tag: 'Replacement being prepared' },
  { name: 'a replacement shipped', report: { status: 'replacement_created', replacement_created: true, shipped: true }, banner: 'A replacement is on its way', tag: 'Replacement on its way' },
  { name: 'a refund', report: { status: 'refund_recorded' }, banner: 'Refund issued', tag: 'Refund recorded' },
];
for (const scenario of resolved) {
  test('a lost parcel with ' + scenario.name + ' says so and keeps the Marked lost step', async ({ page }) => {
    await openFixture(page, lostParcel(), scenario.report);
    await page.getByRole('button', { name: 'Open order #FR-10482' }).click();
    const tracker = page.getByRole('region', { name: 'Parcel tracking' });
    await expect(tracker).toHaveAttribute('data-tone', 'ok');
    await expect(tracker.locator('[aria-current="step"]')).toHaveText('Marked lost');
    await expect(tracker.locator('.parcel-tracker-summary')).toContainText('Marked lost');
    await expect(tracker).toContainText(scenario.banner);
    await expect(tracker).not.toContainText('The shop can check whether it can be replaced');
    await expect(tracker).not.toContainText('checking if it can be replaced');
    await expect(tracker.getByRole('button', { name: 'See case' })).toBeVisible();
    // The order's own tag reads the same record, so the two cannot disagree.
    await expect(page.getByRole('region', { name: 'Order details' }).locator('.account-badge').first()).toHaveText(scenario.tag);
  });
}

test('a lost parcel with nothing done yet still says the shop is checking', async ({ page }) => {
  await openFixture(page, lostParcel(), true);
  await page.getByRole('button', { name: 'Open order #FR-10482' }).click();
  const tracker = page.getByRole('region', { name: 'Parcel tracking' });
  await expect(tracker).toHaveAttribute('data-tone', 'lost');
  await expect(tracker).toContainText('We’re checking if it can be replaced.');
  await expect(tracker.getByRole('button', { name: 'See case' })).toBeVisible();
});
