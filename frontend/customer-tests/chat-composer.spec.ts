import { expect, test, type Page } from '@playwright/test';

async function openChat(page: Page, initialCount = 0) {
  const history = Array.from({ length: initialCount }, (_, index) => ({
    message: 'Earlier message ' + index,
    response: { intent: 'help', text: 'Earlier answer ' + index },
  }));
  const conversation = () => ({
    id: 'chat-ui-fixture', selected_order_id: null, selected_shipment_id: null,
    messages: history, cases: [], returns: [],
  });
  await page.route('**/customer-api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/session')) return route.fulfill({ json: { customer_id: 'camille', display_name: 'Camille Martin', role: 'customer', store_id: 'shop' } });
    if (path.endsWith('/orders')) return route.fulfill({ json: [] });
    return route.fulfill({ json: conversation() });
  });
  await page.goto('/customer');
  await page.getByLabel('Customer username').fill('camille');
  await page.getByLabel('Password', { exact: true }).fill('fixture-only');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.getByRole('button', { name: 'Open shop support' }).click();
  return {
    history, input: page.getByLabel('Your message'), send: page.getByRole('button', { name: 'Send message' }),
    log: page.getByRole('log'), dots: page.locator('.support-typing'),
  };
}

test('the draft appears immediately and a reply replaces the dots without losing a second draft', async ({ page }, info) => {
  const { history, input, send, log, dots } = await openChat(page);
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route('**/customer-api/conversations/*/messages', async route => {
    const { message } = route.request().postDataJSON();
    if (++requests === 1) await waiting;
    const response = { intent: 'help', text: message === 'hi' ? 'Hi! How can I help today?' : 'I can check your return.' };
    history.push({ message, response });
    await route.fulfill({ json: response });
  });
  await expect(input).toBeFocused();
  await expect(input).toHaveCSS('outline-style', 'none');
  await expect(page.locator('.support-composer')).toHaveCSS('outline-color', 'rgb(0, 113, 227)');
  await expect(send).toHaveCSS('background-color', 'rgb(245, 245, 247)');
  await expect(send).toHaveCSS('color', 'rgb(210, 210, 215)');
  await input.fill('   ');
  await input.press('Enter');
  expect(requests).toBe(0);
  await input.fill('  hi  ');
  await expect(send).toHaveCSS('background-color', 'rgb(0, 113, 227)');
  await page.screenshot({ path: info.outputPath('01-before-send.png') });
  await input.press('Enter');
  await expect(log.getByText('hi', { exact: true })).toBeVisible();
  await expect(input).toHaveValue('');
  await expect(input).toBeFocused();
  await expect(dots).toBeVisible();
  await expect(dots.locator('i')).toHaveCount(3);
  await expect(dots.locator('i').first()).toHaveCSS('width', '6px');
  await input.fill('Can I return an item?');
  await input.press('Shift+Enter');
  await expect(input).toHaveValue('Can I return an item?\n');
  await input.press('Enter');
  await expect(send).toBeDisabled();
  await expect(page.getByTitle('Wait for the reply…')).toBeVisible();
  expect(requests).toBe(1);
  await page.screenshot({ path: info.outputPath('02-dots-and-second-draft.png') });
  release();
  await expect(log.getByText('Hi! How can I help today?')).toBeVisible();
  await expect(dots).toHaveCount(0);
  await expect(send).toBeEnabled();
  await expect(log.locator('.support-word')).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('03-reply-and-enabled-send.png') });
  await send.click();
  await expect(log.getByText('I can check your return.')).toBeVisible();
  expect(requests).toBe(2);
  await input.press('Escape');
  await expect(page.getByRole('button', { name: 'Open shop support' })).toBeFocused();
});

test('an error and a 30-second timeout keep the bubble and retry reuses the request ID', async ({ page }, info) => {
  const { history, input, send, log, dots } = await openChat(page);
  await page.clock.install();
  const ids: string[] = [];
  let release!: () => void;
  const stalled = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/customer-api/conversations/*/messages', async route => {
    const { message, request_id } = route.request().postDataJSON();
    ids.push(request_id);
    if (ids.length === 1) return route.fulfill({ status: 500, json: {} });
    if (ids.length === 2) {
      await stalled;
      await route.abort().catch(() => {});
      return;
    }
    const response = { intent: 'help', text: 'Your retry came through.' };
    history.push({ message, response });
    await route.fulfill({ json: response });
  });
  const retry = page.getByRole('button', { name: 'Not sent · Retry' });
  await input.fill('Help with my order');
  await page.screenshot({ path: info.outputPath('04-before-api-error.png') });
  await send.click();
  await expect(log.getByText('Help with my order', { exact: true })).toBeVisible();
  await expect(retry).toBeVisible();
  await expect(dots).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('04-api-error.png') });
  await retry.click();
  await expect(retry).toHaveCount(0);
  await page.clock.runFor(100);
  await expect(dots).toHaveCount(0);
  await page.clock.runFor(250);
  await expect(dots).toBeVisible();
  await page.screenshot({ path: info.outputPath('05-before-timeout.png') });
  await page.clock.fastForward(30_000);
  await expect(retry).toBeVisible();
  await expect(dots).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('05-timeout.png') });
  release();
  await retry.click();
  await expect(log.getByText('Your retry came through.')).toBeVisible();
  await expect(retry).toHaveCount(0);
  expect(new Set(ids).size).toBe(1);
  expect(ids.length).toBe(3);
  await page.clock.runFor(1_100);
  await page.screenshot({ path: info.outputPath('06-retry-succeeded.png') });
});

test('an incoming reply keeps a reader’s scroll position and offers a jump to the latest message', async ({ page }) => {
  const { history, input, send, log } = await openChat(page, 30);
  await page.route('**/customer-api/conversations/*/messages', async route => {
    const { message } = route.request().postDataJSON();
    const response = { intent: 'help', text: 'This is the new reply.' };
    history.push({ message, response });
    await route.fulfill({ json: response });
  });
  await expect(log.locator('.support-word')).toHaveCount(0);
  await log.evaluate(node => { node.scrollTop = 0; });
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(0);
  await input.fill('A new question');
  await send.click();
  const jump = page.getByRole('button', { name: 'New message ↓' });
  await expect(jump).toBeVisible();
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(0);
  await jump.click();
  await expect(jump).toHaveCount(0);
  await expect.poll(() => log.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop)).toBeLessThan(2);
});
