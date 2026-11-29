import { chatResponse, observeChatResponses } from '../test-support/chat-response';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { test, expect, Page } from '@playwright/test';

async function runtimeProbe(phase: 'pause' | 'interrupt' | 'verify') {
  if (!process.env.COMMERCE_RUNTIME) return;
  const { stdout } = await promisify(execFile)('python3', ['-B', '../scripts/commerce_runtime_probe.py', phase]);
  if (stdout.trim()) console.log(stdout.trim());
}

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
async function staffLogin(page: Page) {
  await page.goto('/staff');
  await page.getByLabel('Username', { exact: true }).fill(staffUsername);
  await page.getByLabel('Password', { exact: true }).fill(staffPassword);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Delivery cases', exact: true })).toBeVisible();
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
async function staffAsk(page: Page, message: string) {
  const launcher = page.getByRole('button', { name: /Ask assistant/ });
  if (await launcher.getAttribute('aria-expanded') === 'false') await launcher.click();
  await page.getByLabel('Message', { exact: true }).fill(message);
  const reply = page.waitForResponse(r => /\/api\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  expect((await reply).ok()).toBeTruthy();
}

async function captureDecision(page: Page, state: string, button: string) {
  const previous = page.viewportSize();
  const panel = page.getByTestId('selected-case');
  const action = panel.getByRole('button', { name: button, exact: true });
  const assistant = page.getByRole('button', { name: /Ask assistant/ });
  const assistantWasOpen = await assistant.getAttribute('aria-expanded') === 'true';
  if (assistantWasOpen) await assistant.click();
  for (const width of [1440, 1100]) {
    await page.setViewportSize({ width, height: 900 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect(action).toBeInViewport({ ratio: 1 });
    await expect(panel.getByRole('region', { name: 'Recommended next step' }).locator('button.primary')).toHaveCount(1);
    const queue = page.getByRole('region', { name: 'Delivery cases' });
    await expect(queue).toHaveCSS('position', 'sticky');
    await expect(queue).toHaveCSS('min-width', '320px');
    const evidence = (await panel.locator('.staff-case-evidence').boundingBox())!;
    const decision = (await panel.locator('.staff-case-decision').boundingBox())!;
    if (width === 1440) expect(decision.x).toBeGreaterThan(evidence.x);
    else expect(decision.y).toBeLessThan(evidence.y);
    await page.screenshot({ path: `artifacts/customer-results/${state}-${width}.png` });
  }
  if (previous) await page.setViewportSize(previous);
  if (assistantWasOpen) await assistant.click();
}

test('the polished queue shows each distinct demo case and a copied case ID', async ({ page, context }, info) => {
  test.skip(!compactDemo, 'Distinct names and products belong to the compact demo.');
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.setViewportSize({ width: 1440, height: 900 });
  await staffLogin(page);
  const queue = page.getByRole('region', { name: 'Delivery cases' });
  const tabs = queue.getByLabel('Case views');
  await expect(tabs).toHaveCSS('display', 'grid');
  const widths = await tabs.getByRole('button').evaluateAll(buttons => buttons.map(button => button.getBoundingClientRect().width));
  expect(Math.max(...widths) - Math.min(...widths)).toBeLessThan(1);
  const selected = page.getByTestId('selected-case');
  const decision = selected.getByRole('region', { name: 'Recommended next step' });
  for (const [city, order, customer, item] of [
    ['lyon', '#FR-10482', 'Camille Martin', 'Canvas tote'],
    ['lille', '#FR-10486', 'Alex Bernard', 'Linen shirt'],
    ['saint-denis', '#FR-10479', 'Chloé Laurent', 'Leather pouch'],
  ]) {
    const row = queue.getByRole('button', { name: new RegExp('^' + order) });
    await expect(row).toContainText(customer + ' · ' + item);
    await row.click();
    await expect(selected.getByRole('heading', { name: order, exact: true })).toBeVisible();
    await expect(selected.locator('.caseheader')).toContainText(customer);
    const primary = decision.locator('button.primary');
    await expect(primary).toHaveCount(1);
    await expect(primary).toHaveCSS('background-color', 'rgb(0, 113, 227)');
    await expect(primary).toHaveCSS('color', 'rgb(255, 255, 255)');
    if (city === 'saint-denis') {
      const timeline = selected.getByRole('region', { name: 'Timeline' });
      await expect(timeline.getByText('Conflict', { exact: true })).toHaveCount(2);
      const lostDate = await timeline.getByRole('listitem').filter({ hasText: 'Marked lost by carrier' }).locator('time').innerText();
      await expect(decision).toContainText('Carrier marked it lost on ' + lostDate + ', but also shows a delivery.');
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: info.outputPath(city + '.png') });
  }
  await selected.getByRole('button', { name: 'Copy case ID' }).click();
  await expect(selected.getByText('Copied', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(await selected.getAttribute('data-case-id'));
});

test('customer Lyon report reaches the same staff case and original conversation shows only verified replacement', async ({ browser, request }) => {
  if (process.env.COMMERCE_RUNTIME) test.setTimeout(180_000);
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

    await staffLogin(staff);
    await staffAsk(staff, 'What can you help me?');
    await expect(staff.getByRole('log')).toContainText('delivery totals');
    await expect(staff.getByRole('log')).toContainText('investigate a case');
    const queue = staff.getByRole('region', { name: 'Delivery cases', exact: true });
    if (compactDemo) {
      await expect(queue.locator('.staff-case-rows').getByRole('button')).toHaveCount(3);
      await expect(queue).toContainText('#FR-10486');
      await expect(queue).toContainText('#FR-10479');
      await customer.getByRole('button', { name: 'My orders', exact: true }).click();
      const orders = customer.getByRole('region', { name: 'Your orders' });
      await expect(orders.getByRole('button', { name: 'Open order #FR-10491', exact: true })).toBeVisible();
      await expect(orders.getByRole('button', { name: 'Open order #FR-10479', exact: true })).toHaveCount(0);
    }
    await queue.getByRole('button').filter({ hasText: '#FR-10482' }).click();
    await expect(staff.getByRole('region', { name: 'Selected case', exact: true })
      .getByRole('heading', { name: '#FR-10482', exact: true })).toBeInViewport();
    await expect(staff.getByTestId('selected-case')).toHaveAttribute('data-case-id', filed.case_id);
    await expect(staff.getByRole('heading', { name: 'Timeline', exact: true }).locator('..')).toContainText('My parcel never arrived. Please report it missing.');
    await staffAsk(staff, 'Which parcels are late?');
    await expect(staff.getByRole('log')).toContainText('overdue parcels in the exception queue');
    await runtimeProbe('pause');
    const investigate = staff.getByRole('button', { name: 'Investigate shipment', exact: true });
    await expect(investigate).toBeVisible();
    await captureDecision(staff, 'not-investigated', 'Investigate shipment');
    const started = staff.waitForResponse(response => /\/api\/conversations\/[^/]+\/messages$/.test(response.url()) && response.request().method() === 'POST');
    await investigate.click();
    expect((await started).ok()).toBeTruthy();
    await runtimeProbe('interrupt');
    await expect(staff.getByRole('button', { name: 'Approve replacement', exact: true })).toBeVisible({ timeout: process.env.COMMERCE_RUNTIME ? 90_000 : 60_000 });
    await expect(staff.getByLabel('Investigation progress')).toContainText('Replacement proposal ready for review');
    await expect(staff.getByLabel('Investigation progress')).toContainText('Checked:');
    const conditions = staff.getByRole('region', { name: 'Conditions' });
    await expect(conditions.getByText('7 of 7 met')).toBeVisible();
    await expect(conditions.getByText('7 met · show')).toBeVisible();
    await captureDecision(staff, 'ready-to-approve', 'Approve replacement');
    const headers = auth(staffUsername, staffPassword);
    const before = await (await request.get('/api/cases/' + filed.case_id, { headers })).json();
    expect(before.approval).toBeNull();
    expect(before.operation).toBeNull();
    await staffAsk(staff, "What's still missing?");
    const afterStatus = await (await request.get('/api/cases/' + filed.case_id, { headers })).json();
    expect(afterStatus.proposal.id).toBe(before.proposal.id);
    expect(afterStatus.generation).toBe(before.generation);
    await staff.getByRole('button', { name: 'Approve replacement', exact: true }).click();
    const approval = staff.getByRole('dialog');
    await expect(approval).not.toContainText(before.proposal.content_hash);
    const approvalRequest = staff.waitForRequest(row => row.url().endsWith('/review') && row.method() === 'POST');
    await approval.getByRole('button', { name: 'Confirm approval', exact: true }).click();
    expect((await approvalRequest).postDataJSON()).toMatchObject({
      proposal_id: before.proposal.id, generation: before.generation, content_hash: before.proposal.content_hash,
     });
    expect((await (await request.get('/api/cases/' + filed.case_id, { headers })).json()).operation).toBeNull();
    const awaitingView = await (await request.get('/customer-api/conversations/' + conversationID, { headers: auth('camille', camillePassword) })).json();
    expect(awaitingView.cases.find((row: { case_id: string }) => row.case_id === filed.case_id).replacement_created).toBe(false);
    await staff.getByRole('button', { name: 'Create replacement', exact: true }).click();
    await staff.getByRole('button', { name: 'Confirm replacement', exact: true }).click();
    await expect(staff.getByRole('heading', { name: 'Replacement confirmed', exact: true })).toBeVisible({ timeout: 30_000 });
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();
    await expect(caseCard).toContainText(/replacement.*created/i, { timeout: 15_000 });
    await expect(caseCard).toContainText(/not.*shipped|hasn.t.*shipped/i);
    await customer.reload();
    await customerLoginAfterReload(customer);
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();
    expect(await customer.getByTestId('customer-conversation').getAttribute('data-conversation-id')).toBe(conversationID);
    await expect(caseCard).toContainText(/replacement.*created/i);
    await customer.screenshot({ path: 'artifacts/customer-results/customer-verified-replacement.png', fullPage: true });
    const view = await (await request.get('/customer-api/conversations/' + conversationID, { headers: auth('camille', camillePassword) })).json();
    expect(view.cases.some((row: { case_id: string; replacement_created: boolean }) => row.case_id === filed.case_id && row.replacement_created)).toBe(true);
    const serialized = JSON.stringify(view);
    for (const internal of ['content_hash', 'compensation_history', 'on_hand', 'reserved_units', 'evidence_current']) expect(serialized).not.toContain(internal);
    const finalCase = await (await request.get('/api/cases/' + filed.case_id, { headers })).json();
    expect((await request.post('/api/cases/' + filed.case_id + '/execute', { headers, data: { operation_id: finalCase.operation.operation_id } })).status()).toBe(409);
    await runtimeProbe('verify');
  } finally { await customerContext.close(); await staffContext.close(); }
});

for (const scenario of [
  {
    order: 'OVERDUE', city: 'Lille',
    carrier: 'In transit',
  },
  {
    order: 'CONFLICT', city: 'Saint-Denis',
    carrier: 'Marked lost by carrier',
  },
]) {
  test(`${scenario.city} carrier evidence leaves the case for staff without a replacement`, async ({ page, request }) => {
    await staffLogin(page);
    const queue = page.getByRole('region', { name: 'Delivery cases', exact: true });
    await queue.getByRole('button', { name: new RegExp(scenario.order === "OVERDUE" ? "^#FR-10486" : "^#FR-10479") }).click();
    const selected = page.getByRole('region', { name: 'Selected case', exact: true });
    await expect(selected.getByRole('heading', { name: scenario.order === "OVERDUE" ? "#FR-10486" : "#FR-10479", exact: true })).toBeVisible();
    await expect(selected).toContainText(scenario.city);
    await expect(selected.getByRole('region', { name: 'Timeline' })).toContainText(scenario.carrier);

    await selected.getByRole('button', { name: 'Investigate shipment', exact: true }).click();
    const decision = selected.getByRole('region', { name: 'Recommended next step' });
    const heading = scenario.order === 'CONFLICT' ? 'Carriers disagree on this parcel' : 'Can’t propose a fix yet';
    await expect(decision.getByRole('heading', { name: heading })).toBeVisible({ timeout: 60_000 });
    await expect(selected.getByRole('region', { name: 'Conditions' })).toContainText('Carrier confirms loss');
    await expect(decision).toContainText(scenario.order === 'CONFLICT' ? 'Check with the carrier before promising a replacement.' :
      'Ask the carrier for a tracking update or proof of delivery.');
    if (scenario.order === 'OVERDUE') await captureDecision(page, 'blocked', 'Check again');
    await expect(selected.getByRole('button', { name: 'Approve replacement', exact: true })).toHaveCount(0);
    await expect(selected.getByRole('button', { name: 'Create replacement', exact: true })).toHaveCount(0);

    const headers = auth(staffUsername, staffPassword);
    const cases = await (await request.get('/api/cases', { headers })).json();
    const row = cases.find((candidate: { order_id: string }) => candidate.order_id === scenario.order);
    expect(row).toBeTruthy();
    const detail = await (await request.get('/api/cases/' + row.id, { headers })).json();
    expect(detail.status).toBe('needs_review');
    expect(detail.assessment.facts.loss_confirmed).toBeNull();
    expect(detail.proposal).toBeNull();
    expect(detail.approval).toBeNull();
    expect(detail.operation).toBeNull();
  });
}

test('staff proxy outage offers a safe retry and clears the password', async ({ page }) => {
  await page.route('**/api/session', route => route.fulfill({
    status: 502, contentType: 'text/html', body: '<h1>Bad gateway</h1>',
  }));
  await page.goto('/staff');
  await page.getByLabel('Username', { exact: true }).fill(staffUsername);
  const password = page.getByLabel('Password', { exact: true });
  await password.fill('fictional-proxy-outage-only');
  const signIn = page.getByRole('button', { name: 'Sign in', exact: true });
  await signIn.click();
  const alert = page.getByRole('alert');
  await expect(alert).toContainText('Try again');
  await expect(alert).not.toContainText(/Bad gateway|PostgreSQL|database|migration|JSON/);
  await expect(password).toHaveValue('');

  await page.unroute('**/api/session');
  await password.fill(staffPassword);
  await signIn.click();
  await expect(page.getByRole('region', { name: 'Delivery overview' })).toBeVisible();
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
  await page.goto('/staff');
  await expect(page.getByRole('link', { name: 'Customer help', exact: true })).toHaveAttribute('href', '/customer');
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

if (compactDemo) {
  test('a customer selects one return item and staff authorize the same case', async ({ browser }) => {
    const customerContext = await browser.newContext();
    const staffContext = await browser.newContext();
    try {
      const customer = await customerContext.newPage();
      const staff = await staffContext.newPage();
      await customerLogin(customer);
      await openCustomerOrder(customer, '#FR-10491');
      await customer.getByRole('button', { name: 'Return an item', exact: true }).click();
      await customer.getByRole('button', { name: 'Send message', exact: true }).click();
      const eligibility = customer.getByRole('region', { name: 'Return eligibility' });
      await expect(eligibility).toContainText('Choose one item');
      await expect(eligibility.getByRole('button', { name: 'Start return' })).toHaveCount(0);
      await eligibility.getByLabel('Return item').selectOption('return-tote');
      await expect(eligibility.getByRole('button', { name: 'Start return' })).toBeVisible();
      const ambiguous = await customerAsk(customer, 'Can I return something from RETURN and PARCEL-LYON?');
      expect(ambiguous.intent).toBe('clarify');
      await expect(eligibility).toHaveCount(0);
      await customer.getByRole('button', { name: 'Return an item', exact: true }).click();
      await customer.getByRole('button', { name: 'Send message', exact: true }).click();
      await eligibility.getByLabel('Return item').selectOption('return-tote');
      await eligibility.getByRole('button', { name: 'Start return' }).click();
      await customer.getByRole('button', { name: 'My cases', exact: true }).click();
      const updates = customer.getByRole('region', { name: 'Your case updates' });
      const caseCard = updates.getByRole('article').filter({ hasText: 'RETURN' });
      await expect(caseCard).toBeVisible();
      const reference = (await caseCard.getByText(/Order #FR-10491 · Return /).innerText()).split(' · Return ')[1];

      await staffLogin(staff);
      await staff.getByRole('button', { name: 'Return cases', exact: true }).click();
      await staff.getByRole('region', { name: 'Return cases' }).getByRole('button', { name: /RETURN · Canvas tote/ }).click();
      await expect(staff.getByRole('region', { name: 'Selected return' })).toContainText(reference);
      await staff.getByRole('button', { name: 'Investigate return' }).click();
      await staff.getByRole('button', { name: 'Approve return', exact: true }).click();
      await staff.getByRole('dialog').getByRole('button', { name: /confirm return approval/i }).click();
      await expect(caseCard.getByText(/^Authorization RETURN-AUTH-/)).toHaveCount(0);
      await staff.getByRole('button', { name: 'Authorize return', exact: true }).click();
      await staff.getByRole('dialog').getByRole('button', { name: /confirm return authorization/i }).click();
      await expect(caseCard).toContainText('The shop authorized your return.');

      await openCustomerOrder(customer, '#FR-10358');
      await customer.getByRole('button', { name: 'Return an item', exact: true }).click();
      await customer.getByRole('button', { name: 'Send message', exact: true }).click();
      await expect(eligibility).toContainText('The return window for this item has closed.');
      await expect(eligibility.getByRole('button', { name: 'Start return' })).toHaveCount(0);
    } finally {
      await customerContext.close();
      await staffContext.close();
    }
  });
}

if (compactDemo) {
  test('staff approve and separately relink a verified catalog image', async ({ page, request }) => {
    await staffLogin(page);
    await page.getByRole('button', { name: 'Catalog', exact: true }).click();
    const cases = page.getByRole('region', { name: 'Catalog cases' });
    const selected = page.getByRole('region', { name: 'Selected catalog case' });
    await cases.getByRole('button', { name: /TOTE-BLUE/ }).click();
    await expect(selected.getByAltText('Current listing image')).toBeVisible();
    await selected.getByRole('button', { name: 'Investigate image' }).click();
    await expect(selected.getByAltText('Proposed listing image')).toBeVisible();
    await selected.getByRole('button', { name: 'Approve image change' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByAltText('Current listing image')).toBeVisible();
    await expect(dialog.getByAltText('Proposed listing image')).toBeVisible();
    await expect(dialog).not.toContainText('Content hash');
    await dialog.getByRole('button', { name: 'Confirm approval' }).click();
    const headers = auth(staffUsername, staffPassword);
    const approved = await (await request.get('/api/catalog/TOTE-BLUE', { headers })).json();
    expect(approved.current_image_id).toBe('tote-red');
    await selected.getByRole('button', { name: 'Relink image' }).click();
    await dialog.getByRole('button', { name: 'Confirm relink' }).click();
    await expect(selected).toContainText('The shop confirmed the new image is saved.');
    const approvedBody = { proposal_hash: approved.proposal_hash };
    const replay = await request.post('/api/catalog/TOTE-BLUE/confirm', { headers, data: approvedBody });
    expect(replay.ok()).toBeTruthy();
    expect((await replay.json()).receipt.saved_image_id).toBe('tote-blue');

    await cases.getByRole('button', { name: /MUG-WHITE/ }).click();
    await selected.getByRole('button', { name: 'Investigate image' }).click();
    await expect(selected).toContainText(/conflict|disagree/i);
    await expect(selected.getByRole('button', { name: 'Approve image change' })).toHaveCount(0);
  });
}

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
  await page.getByRole('button', { name: 'Track parcel', exact: true }).click();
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
