import { chatResponse, observeChatResponses } from '../test-support/chat-response';
import { test, expect, Page } from '@playwright/test';

const compactDemo = process.env.COMMERCE_COMPACT_DEMO === '1';
const alexOrder = compactDemo ? 'OVERDUE' : 'FLIGHT';

const staffUsername = process.env.COMMERCE_STAFF_USERNAME || 'operator';
const staffPassword = process.env.COMMERCE_STAFF_PASSWORD!;
const camillePassword = process.env.COMMERCE_CUSTOMER_CAMILLE_PASSWORD!;
const alexPassword = process.env.COMMERCE_CUSTOMER_ALEX_PASSWORD!;
if (!staffPassword || !camillePassword || !alexPassword) throw new Error('Set explicit synthetic browser passwords');
const auth = (user: string, password: string) => ({ Authorization: 'Basic ' + Buffer.from(user + ':' + password).toString('base64') });

async function customerLogin(page: Page, user='camille', password=camillePassword) {
  await page.goto('/customer');
  await page.getByLabel('Customer username', { exact: true }).fill(user);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Your orders', exact: true })).toBeVisible();
}
async function copilotLogin(page: Page) {
  await page.goto('/copilot');
  await page.getByLabel('Username', { exact: true }).fill(staffUsername);
  await page.getByLabel('Password', { exact: true }).fill(staffPassword);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByLabel('Message the agent')).toBeVisible();
}
async function copilotSend(page: Page, text: string) {
  await page.getByLabel('Message the agent').fill(text);
  await page.keyboard.press('Enter');
}
async function openSupport(page: Page) {
  const launcher = page.getByRole('button', { name: 'Ask assistant' });
  if (await launcher.getAttribute('aria-expanded') === 'false') await launcher.click();
}
async function openCustomerOrder(page: Page, number: string) {
  const button = page.getByRole('button', { name: 'Open order ' + number, exact: true });
  if (!await button.isVisible()) await page.getByRole('button', { name: 'My orders', exact: true }).click();
  await button.click();
}
async function customerAsk(page: Page, message: string) {
  await observeChatResponses(page);
  await openSupport(page);
  await page.getByLabel('Your message', { exact: true }).fill(message);
  const reply = page.waitForResponse(r => /\/customer-api\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  const response = await reply;
  expect(response.ok()).toBeTruthy();
  return chatResponse(page, response);
}
test('customer Lyon report reaches the same staff case and original conversation shows only verified replacement', async ({ browser, request }) => {
  const customerContext = await browser.newContext();
  const staffContext = await browser.newContext();
  try {
    const customer = await customerContext.newPage();
    const staff = await staffContext.newPage();
    await customerLogin(customer);
    const help = await customerAsk(customer, 'What can you help me?');
    expect(help.intent).toBe('help');
    await expect(customer.getByRole('log')).toContainText('track a parcel');
    await expect(customer.getByRole('log')).toContainText('report it missing');
    expect((await customerAsk(customer, 'How do I return an item?')).intent).toBe('returns_help');
    await expect(customer.getByRole('log')).toContainText('return instructions');
    await openCustomerOrder(customer, '#FR-10482');
    const summary = await customerAsk(customer, 'What did I order in #FR-10482?');
    expect(summary.intent).toBe('order_summary');
    await expect(customer.getByRole('log')).toContainText('#FR-10482 includes');
    await customerAsk(customer, 'What is my delivery status?');
    await customer.getByRole('button', { name: 'Report a problem', exact: true }).click();
    await expect(customer.getByLabel('Your message', { exact: true })).toHaveValue('My parcel never arrived. Please report it missing.');
    const report = customer.waitForResponse(r => /\/customer-api\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
    await customer.getByRole('button', { name: 'Send message', exact: true }).click();
    const reply = await report;
    expect(reply.ok()).toBeTruthy();
    const filed = await chatResponse(customer, reply);
    expect(filed.case_id).toBeTruthy();
    const conversationID = await customer.getByTestId('customer-conversation').getAttribute('data-conversation-id');
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();
    const caseCard = customer.getByRole('region', { name: 'Your case updates' }).getByRole('article').filter({ hasText: filed.case_id });
    await expect(caseCard).toBeVisible();
    const repeat = await customerAsk(customer, 'My parcel never arrived. Please report it missing.');
    expect(repeat.case_id).toBe(filed.case_id);

    await copilotLogin(staff);
    if (compactDemo) {
      await staff.getByRole('button', { name: 'What needs my attention today?' }).click();
      // The compact demo has three open cases: a lost parcel (Camille's), a late one and an evidence conflict.
      const open = staff.getByRole('region', { name: 'Open exceptions' });
      for (const group of ['Lost', 'Late', 'Evidence conflict']) await expect(open).toContainText(group);
      await expect(open).toContainText('FR-10479');
      await customer.getByRole('button', { name: 'My orders', exact: true }).click();
      const orders = customer.getByRole('region', { name: 'Your orders' });
      await expect(orders.getByRole('button', { name: 'Open order #FR-10482', exact: true })).toBeVisible();
      await expect(orders.getByRole('button', { name: 'Open order #FR-10479', exact: true })).toHaveCount(0);
    }
    await copilotSend(staff, 'Investigate FR-10482');
    const proposal = staff.getByRole('region', { name: 'Proposal FR-10482' });
    await expect(proposal).toBeVisible({ timeout: 60_000 });
    const headers = auth(staffUsername, staffPassword);
    const before = await (await request.get('/api/cases/' + filed.case_id, { headers })).json();
    expect(before.approval).toBeNull();
    expect(before.operation).toBeNull();
    const approvalRequest = staff.waitForRequest(row => row.url().endsWith('/review') && row.method() === 'POST');
    await proposal.getByRole('button', { name: 'Approve this exact proposal' }).click();
    expect((await approvalRequest).postDataJSON()).toMatchObject({
      proposal_id: before.proposal.id, generation: before.generation, content_hash: before.proposal.content_hash,
    });
    await expect(proposal).toContainText('Approved by you');
    expect((await (await request.get('/api/cases/' + filed.case_id, { headers })).json()).operation).toBeNull();
    const awaitingView = await (await request.get('/customer-api/conversations/' + conversationID, { headers: auth('camille', camillePassword) })).json();
    expect(awaitingView.cases.find((row: { case_id: string }) => row.case_id === filed.case_id).replacement_created).toBe(false);
    await proposal.getByRole('button', { name: /Confirm and create/ }).click();
    await expect(proposal).toContainText('Replacement created', { timeout: 45_000 });
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();
    await expect(caseCard).toContainText(/replacement.*created/i, { timeout: 15_000 });
    await expect(caseCard).toContainText(/not.*shipped|hasn.t.*shipped/i);
    await customer.reload();
    await customerLoginAfterReload(customer);
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();
    expect(await customer.getByTestId('customer-conversation').getAttribute('data-conversation-id')).toBe(conversationID);
    await expect(caseCard).toContainText(/replacement.*created/i);
    // The parcel tracker agrees with the case: still "Marked lost", but no longer "the shop can check whether it can be replaced".
    await openCustomerOrder(customer, '#FR-10482');
    const tracker = customer.getByRole('region', { name: 'Parcel tracking' });
    await expect(tracker).toContainText('A replacement is being prepared', { timeout: 15_000 });
    await expect(tracker.locator('[aria-current="step"]')).toHaveText('Marked lost');
    await expect(tracker).not.toContainText('can check whether it can be replaced');
    await expect(tracker.getByRole('button', { name: 'See case' })).toBeVisible();
    await customer.screenshot({ path: 'artifacts/customer-results/customer-verified-replacement.png', fullPage: true });
    const view = await (await request.get('/customer-api/conversations/' + conversationID, { headers: auth('camille', camillePassword) })).json();
    expect(view.cases.some((row: { case_id: string; replacement_created: boolean }) => row.case_id === filed.case_id && row.replacement_created)).toBe(true);
    const serialized = JSON.stringify(view);
    for (const internal of ['content_hash', 'compensation_history', 'on_hand', 'reserved_units', 'evidence_current']) expect(serialized).not.toContain(internal);
    const finalCase = await (await request.get('/api/cases/' + filed.case_id, { headers })).json();
    expect((await request.post('/api/cases/' + filed.case_id + '/execute', { headers, data: { operation_id: finalCase.operation.operation_id } })).status()).toBe(409);
  } finally { await customerContext.close(); await staffContext.close(); }
});

async function customerLoginAfterReload(page: Page) {
  // Credentials stay in memory, so a page reload asks for authentication again.
  await page.getByLabel('Customer username', { exact: true }).fill('camille');
  await page.getByLabel('Password', { exact: true }).fill(camillePassword);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Your orders', exact: true })).toBeVisible();
}

test('customer ownership and staff permissions hold, including split shipments in the full fixture', async ({ browser, request }) => {
  const first = await browser.newContext();
  const second = await browser.newContext();
  try {
    const camille = await first.newPage();
    const alex = await second.newPage();
    await customerLogin(camille);
    if (!compactDemo) {
      await openCustomerOrder(camille, '#FR-10475');
      const ambiguous = await customerAsk(camille, 'My parcel never arrived. Please report it missing.');
      expect(ambiguous.intent).toBe('clarify');
      expect(ambiguous.case_id).toBeFalsy();
      await expect(camille.getByRole('group', { name: 'Choose a parcel' }).getByRole('button')).toHaveCount(2);
    }
    const identity = await camille.getByTestId('customer-conversation').getAttribute('data-conversation-id');
    const orders = await (await request.get('/customer-api/orders', { headers: auth('camille', camillePassword) })).json();
    const lyon = orders.find((row: { id: string }) => row.id === 'LYON');
    const cases = await (await request.get('/api/cases', { headers: auth(staffUsername, staffPassword) })).json();
    const lyonCase = cases.find((row: { order_id: string }) => row.order_id === 'LYON');
    expect(lyonCase).toBeTruthy();
    await customerLogin(alex, 'alex', alexPassword);
    await expect(alex.getByRole('region', { name: 'Your orders' })).not.toContainText('#FR-10482');
    const other = auth('alex', alexPassword);
    for (const path of ['/customer-api/orders/LYON', '/customer-api/parcels/' + lyon.parcels[0].shipment_id, '/customer-api/cases/' + lyonCase.id, '/customer-api/conversations/' + identity]) {
      expect((await request.get(path, { headers: other })).status()).toBe(404);
    }
    expect((await request.post('/customer-api/conversations/' + identity + '/messages', { headers: other, data: { message: 'status', request_id: 'OTHER-REPLAY' } })).status()).toBe(404);
    expect((await request.get('/api/orders', { headers: other })).status()).toBe(401);
    expect((await request.get('/customer-api/orders', { headers: auth(staffUsername, staffPassword) })).status()).toBe(401);
    const helper = auth('staff', process.env.COMMERCE_HELPER_PASSWORD!);
    expect((await request.post('/api/cases/' + lyonCase.id + '/review', { headers: helper, data: { generation: 1, proposal_id: 'guessed', content_hash: '0'.repeat(64), decision: 'approve' } })).status()).toBe(403);
    expect((await request.post('/api/cases/' + lyonCase.id + '/execute', { headers: helper, data: { operation_id: 'guessed' } })).status()).toBe(403);
  } finally { await first.close(); await second.close(); }
});

test('missing selection and ambiguous references require a fresh parcel choice before reporting', async ({ page, request }) => {
  await customerLogin(page);
  const initial = await customerAsk(page, 'My parcel never arrived. Please report it missing.');
  expect(initial.intent).toBe('clarify');
  expect(initial.case_id).toBeFalsy();
  await openCustomerOrder(page, '#FR-10482');
  const question = await customerAsk(page, 'Can you check whether my parcel never arrived?');
  expect(question.intent).not.toBe('report_nonreceipt');
  expect(question.case_id).toBeFalsy();
  if (!compactDemo) {
    const ambiguous = await customerAsk(page, 'Please report LYON or SPLIT missing.');
    expect(ambiguous.intent).toBe('clarify');
    expect(ambiguous.case_id).toBeFalsy();
    const unresolved = await customerAsk(page, 'Please report it missing.');
    expect(unresolved.intent).toBe('clarify');
    expect(unresolved.case_id).toBeFalsy();
    await openCustomerOrder(page, '#FR-10482');
    const splitReference = await customerAsk(page, 'Please report SPLIT missing.');
    expect(splitReference.intent).toBe('clarify');
    expect(splitReference.case_id).toBeFalsy();
    const stillUnresolved = await customerAsk(page, 'Please report it missing.');
    expect(stillUnresolved.intent).toBe('clarify');
    expect(stillUnresolved.case_id).toBeFalsy();
  }
  const camilleID = await page.getByTestId('customer-conversation').getAttribute('data-conversation-id');
  const alex = auth('alex', alexPassword);
  const owned = await (await request.post('/customer-api/conversations', { headers: alex, data: {} })).json();
  expect((await request.post('/customer-api/conversations/' + owned.id + '/select', { headers: alex,
    data: { order_id: 'LYON', shipment_id: 'PARCEL-LYON' } })).status()).toBe(404);
  expect((await request.post('/customer-api/conversations/' + owned.id + '/select', { headers: alex,
    data: { order_id: alexOrder, shipment_id: 'PARCEL-LYON' } })).status()).toBe(404);
  expect((await request.post('/customer-api/conversations/' + camilleID + '/select', { headers: alex,
    data: { order_id: alexOrder, shipment_id: 'PARCEL-' + alexOrder } })).status()).toBe(404);
});

test('late customer responses cannot replace another account’s conversation after sign-out', async ({ page }) => {
  await customerLogin(page);
  const original = await page.getByTestId('customer-conversation').getAttribute('data-conversation-id');
  let releaseResponse!: () => void;
  let selectionObserved!: () => void;
  let responseFinished!: () => void;
  const held = new Promise<void>(resolve => { releaseResponse = resolve; });
  const observed = new Promise<void>(resolve => { selectionObserved = resolve; });
  const finished = new Promise<void>(resolve => { responseFinished = resolve; });
  await page.route('**/customer-api/conversations/*/select', async route => {
    const response = await route.fetch();
    selectionObserved();
    await held;
    await route.fulfill({ response });
    responseFinished();
  });
  try {
    await openCustomerOrder(page, '#FR-10482');
    await openSupport(page);
    await observed;
    await page.getByRole('button', { name: 'Sign out', exact: true }).click();
    await page.getByLabel('Customer username', { exact: true }).fill('alex');
    await page.getByLabel('Password', { exact: true }).fill(alexPassword);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByRole('region', { name: 'Your orders' })).toContainText(compactDemo ? '#FR-10486' : '#FR-10488');
    const alexConversation = await page.getByTestId('customer-conversation').getAttribute('data-conversation-id');
    expect(alexConversation).not.toBe(original);
    const delayed = page.waitForResponse(response => /\/customer-api\/conversations\/[^/]+\/select$/.test(response.url()));
    releaseResponse();
    await finished;
    await (await delayed).finished();
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    await expect(page.getByTestId('customer-conversation')).toHaveAttribute('data-conversation-id', alexConversation!);
    await expect(page.getByTestId('customer-conversation')).not.toContainText('#FR-10482');
  } finally { releaseResponse(); }
});

test('temporary conversation read failure keeps the saved conversation for retry', async ({ page }) => {
  await customerLogin(page);
  const original = await page.getByTestId('customer-conversation').getAttribute('data-conversation-id');
  await page.reload();
  let created = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && /\/customer-api\/conversations$/.test(request.url())) created++;
  });
  await page.route('**/customer-api/conversations/' + original, route => route.fulfill({
    status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Synthetic temporary outage' }),
  }));
  await page.getByLabel('Customer username', { exact: true }).fill('camille');
  await page.getByLabel('Password', { exact: true }).fill(camillePassword);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Please try again');
  expect(created).toBe(0);
  await page.unroute('**/customer-api/conversations/' + original);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByTestId('customer-conversation')).toHaveAttribute('data-conversation-id', original!);
});

test('account orders stay usable with support open and the mobile panel fills the viewport', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await customerLogin(page);
  const launcher = page.getByRole('button', { name: 'Ask assistant' });
  const panel = page.getByTestId('customer-conversation');
  const input = page.getByRole('textbox', { name: 'Your message' });
  const screenshots = process.env.ACCOUNT_SCREENSHOTS;
  await expect(panel).toBeHidden();
  if (screenshots) await page.screenshot({ path: screenshots + '/account-collapsed.png' });
  await page.keyboard.press('Control+j');
  await expect(input).toBeFocused();
  const desktop = (await panel.boundingBox())!;
  expect(desktop.width).toBeCloseTo(360);
  expect(desktop.height).toBeGreaterThan(500);
  await expect(panel).toHaveCSS('position', 'relative');
  const order = (await page.getByRole('button', { name: 'Open order #FR-10482' }).boundingBox())!;
  expect(order.x + order.width).toBeLessThan(desktop.x);
  if (screenshots) await page.screenshot({ path: screenshots + '/account-chat-open.png', animations: 'disabled' });
  await input.fill('What can you help me?');
  await input.press('Shift+Enter');
  await expect(input).toHaveValue('What can you help me?\n');
  await input.press('Enter');
  await expect(panel.getByRole('log')).toContainText('track a parcel');
  await page.getByRole('button', { name: 'Account details', exact: true }).first().click();
  await expect(page.getByRole('region', { name: 'Account details' })).toBeVisible();
  await panel.getByRole('button', { name: 'Close chat' }).click();
  await expect(launcher).toBeFocused();
  await launcher.click();
  await expect(panel.getByRole('log')).toContainText('track a parcel');
  await input.press('Escape');
  await expect(launcher).toBeFocused();

  await page.setViewportSize({ width: 1080, height: 900 });
  await launcher.click();
  await expect(panel).toHaveCSS('position', 'fixed');
  expect((await panel.boundingBox())!.width).toBeCloseTo(360);
  if (screenshots) await page.screenshot({ path: screenshots + '/account-chat-drawer.png', animations: 'disabled' });
  await panel.getByRole('button', { name: 'Close chat' }).click();

  await page.setViewportSize({ width: 390, height: 844 });
  await openCustomerOrder(page, '#FR-10482');
  await page.getByRole('button', { name: 'Get help', exact: true }).click();
  await expect(panel).toContainText('About order #FR-10482');
  await expect(input).toHaveValue('What is my delivery status?');
  if (screenshots) await page.screenshot({ path: screenshots + '/account-chat-mobile.png', animations: 'disabled' });
  await expect.poll(async () => Math.round((await panel.boundingBox())!.y)).toBe(0);
  const mobile = (await panel.boundingBox())!;
  expect(mobile.x).toBeCloseTo(0);
  expect(mobile.width).toBeCloseTo(390);
  expect(mobile.height).toBeCloseTo(844);
  await panel.getByRole('button', { name: 'Remove order context' }).click();
  await expect(panel.getByRole('button', { name: 'Send message' })).toBeDisabled();
  await panel.getByRole('combobox', { name: 'Attach order' }).selectOption('LYON');
  await expect(panel.getByRole('button', { name: 'Send message' })).toBeEnabled();
  await panel.getByRole('button', { name: 'Close chat' }).click();
  await expect(launcher).toBeFocused();
});

test('a staff reply reaches Camille in the original conversation without reloading', async ({ browser }) => {
  const customerContext = await browser.newContext();
  const staffContext = await browser.newContext();
  const customer = await customerContext.newPage();
  const staff = await staffContext.newPage();
  try {
    await customerLogin(customer);
    await openCustomerOrder(customer, '#FR-10482');
    const report = await customerAsk(customer, 'My parcel never arrived');
    expect(report.case_id).toBeTruthy();
    await copilotLogin(staff);
    // A draft is written from an investigated case, so the staff member investigates first.
    await copilotSend(staff, 'Investigate FR-10482');
    await expect(staff.getByRole('region', { name: 'Proposal FR-10482' })).toBeVisible({ timeout: 60_000 });
    await copilotSend(staff, 'Draft the customer reply for FR-10482');
    const draft = staff.getByRole('region', { name: 'Reply FR-10482' });
    await expect(draft).toBeVisible({ timeout: 30_000 });
    const text = 'We’re checking the parcel with the carrier and will update you here.';
    await draft.getByRole('textbox').fill(text);
    await draft.getByRole('button', { name: 'Send reply', exact: true }).click();
    await expect(draft.getByRole('status')).toContainText('Sent', { timeout: 20_000 });
    await expect(customer.getByRole('log')).toContainText(text, {timeout: 10_000});
    await expect(customer.getByRole('log')).toContainText('From the Maison Paris team');
    await expect(customer.locator('.customer-update-toast')).toContainText('New message from Maison Paris', {timeout: 10_000});
    await customer.getByLabel(/Updates, .* unread/).click();
    const updates = customer.getByRole('region', {name: 'Updates', exact: true});
    await expect(updates).toContainText('#FR-10482');
    await updates.getByRole('button', {name: 'Mark all as read'}).click();
    await expect(customer.getByLabel('Updates, 0 unread')).toBeVisible();
  } finally {
    await staffContext.close();
    await customerContext.close();
  }
});
