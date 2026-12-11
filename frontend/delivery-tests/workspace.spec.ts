import { chatResponse, observeChatResponses } from '../test-support/chat-response';
import { test, expect, Page } from '@playwright/test';

const username = process.env.COMMERCE_STAFF_USERNAME || 'operator';
const password = process.env.COMMERCE_STAFF_PASSWORD;
if (!password) throw new Error('Set an explicit fictional COMMERCE_STAFF_PASSWORD');
const headers = { Authorization: 'Basic ' + Buffer.from(username + ':' + password).toString('base64') };

async function login(page: Page, path='/staff/classic') {
  await page.goto(path);
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password!);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Delivery overview', exact: true })).toBeVisible();
}

async function ask(page: Page, message: string) {
  await observeChatResponses(page);
  const launcher = page.getByRole('button', { name: /Ask assistant/ });
  if (await launcher.getAttribute('aria-expanded') === 'false') await launcher.click();
  await page.getByLabel('Message', { exact: true }).fill(message);
  const reply = page.waitForResponse(r => /\/api\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  const response = await reply;
  expect(response.ok()).toBeTruthy();
  return chatResponse(page, response);
}

test('staff can sign in from a bookmark for a case that no longer exists', async ({ page }) => {
  await page.goto('/staff/classic#case=CASE-STALE-BOOKMARK');
  const usernameInput = page.getByLabel('Username', { exact: true });
  await expect(usernameInput).toHaveValue('');
  await usernameInput.fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password!);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Delivery cases', exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('That case link is no longer available');
  await expect(page.getByTestId('selected-case').getByRole('heading').first()).toBeVisible();
});

test('a policy denial opens its governing clause without offering approval', async ({ page }) => {
  const denied = process.env.COMMERCE_POLICY_DENIED_CASE_ID;
  if (!denied) throw new Error('Start the delivery browser runner to seed the denied case');
  await login(page, '/staff/classic#case=' + denied);
  await expect(page.getByTestId('selected-case')).toHaveAttribute('data-case-id', denied);
  const conditions = page.getByRole('region', { name: 'Conditions' });
  await conditions.getByRole('link', { name: 'Policy §3.2 · Replacement quantity limit' }).click();
  const result = page.getByRole('dialog', { name: 'Policy check result' });
  await expect(result).toContainText('maximum replacement quantity of 10 units');
  await expect(result.getByRole('link', { name: 'Open policy source' })).toHaveAttribute('href', '/api/policies/v2/demo-store.en.v100.replacement.3.2');
  await expect(result.getByRole('button', { name: /approve/i })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(result).toHaveCount(0);
});

test('delivery questions expose computed totals and explicit links; Lyon investigation needs exact approval then confirmation', async ({ page, request, browser }) => {
  await login(page);
  const report = await (await request.get('/api/deliveries', { headers })).json();
  expect({ completed: report.completed, open: report.open, overdue: report.overdue, exceptions: report.exceptions }).toEqual({ completed: 3, open: 9, overdue: 8, exceptions: 9 });
  const overview = page.getByRole('region', { name: 'Delivery overview', exact: true });
  await expect(overview.getByText(String(report.completed), { exact: true }).first()).toBeVisible();
  await expect(overview).toContainText('Paris time');
  await expect(overview.getByTestId('report-start')).toHaveAttribute('datetime', report.start);
  await expect(overview.getByTestId('report-end')).toHaveAttribute('datetime', report.end);
  const visibleFreshness = await overview.getByTestId('report-freshness').getAttribute('datetime');
  expect(Math.abs(Date.parse(visibleFreshness!) - Date.parse(report.as_of))).toBeLessThan(15_000);
  const weekly = await ask(page, 'How many deliveries did we complete this week?');
  expect(weekly.report.completed).toBe(report.completed);
  await expect(page.getByRole('log')).toContainText(weekly.text);
  const problems = await ask(page, 'Were there any problems?');
  expect(problems.case_links.length).toBeGreaterThan(0);
  const lyon = (await (await request.get('/api/exceptions', { headers })).json()).find((r: { order_id: string }) => r.order_id === 'LYON');
  expect(lyon).toBeTruthy();
  await page.getByRole('log').getByRole('button', { name: `Open #FR-10482 · ${lyon.shipment_id}`, exact: true }).last().click();
  await expect(page.getByTestId('selected-case')).toHaveAttribute('data-case-id', lyon.case_id);
  const fixed = await ask(page, 'Fix this');
  expect(fixed.selected_case_id).toBe(lyon.case_id);
  await expect(page.getByRole('button', { name: 'Approve replacement', exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole('region', { name: 'Conditions' })).toContainText('7 of 7 met');
  await expect(page.getByText('Technical details', { exact: true })).toHaveCount(0);
  const caseTimeline = page.getByRole('region', { name: 'Timeline', exact: true });
  const updates = caseTimeline.getByRole('list', { name: 'Case events' }).getByRole('listitem');
  await expect(updates).toHaveCount(3);
  await caseTimeline.getByRole('button', { name: 'Show all events', exact: true }).click();
  expect(await updates.count()).toBeGreaterThan(3);
  const timelineCitation = caseTimeline.getByRole('link', { name: 'Policy §3.1 · Confirmed loss replacement' });
  await expect(timelineCitation).toHaveAttribute('href', '/api/policies/v2/demo-store.en.v100.replacement.3.1');
  await timelineCitation.click();
  await expect(caseTimeline.getByText(/current carrier evidence confirms that the parcel was lost/)).toBeVisible();
  await timelineCitation.click();
  const timestamps = await caseTimeline.locator('time').evaluateAll(rows =>
    rows.map(row => Date.parse((row as HTMLTimeElement).dateTime)));
  expect(timestamps).toEqual([...timestamps].sort((a, b) => b - a));
  await caseTimeline.getByRole('button', { name: 'Show latest three' }).click();
  const detail = async () => (await request.get('/api/cases/' + lyon.case_id, { headers })).json();
  const before = await detail();
  expect(before.approval).toBeNull();
  expect(before.operation).toBeNull();
  const helperContext=await browser.newContext();
  try {
    const helper=await helperContext.newPage();
    await helper.goto('/staff/classic#case=' + lyon.case_id);
    await helper.getByLabel('Username',{exact:true}).fill('staff');
    await helper.getByLabel('Password',{exact:true}).fill(process.env.COMMERCE_HELPER_PASSWORD!);
    await helper.getByRole('button',{name:'Sign in',exact:true}).click();
    await expect(helper.getByTestId('selected-case')).toHaveAttribute('data-case-id', lyon.case_id);
    await expect(helper.getByText('An approver must review this replacement and confirm its creation separately.',{exact:true})).toBeVisible();
    await expect(helper.getByRole('button',{name:'Approve replacement',exact:true})).toHaveCount(0);
    await expect(helper.getByRole('button',{name:'Create replacement',exact:true})).toHaveCount(0);
  } finally { await helperContext.close(); }
  await ask(page, "What's still missing?");
  expect((await detail()).proposal.id).toBe(before.proposal.id);
  expect((await detail()).generation).toBe(before.generation);
  await page.getByTestId('staff-conversation').getByRole('button', { name: 'Approve', exact: true }).click();
  const approval = page.getByRole('dialog');
  await expect(approval).not.toContainText(before.proposal.content_hash);
  const resultCitation = approval.getByRole('link', { name: 'Policy §3.1 · Confirmed loss replacement' });
  await resultCitation.click();
  await expect(approval.getByText(/current carrier evidence confirms that the parcel was lost/)).toBeVisible();
  await expect(approval.getByRole('button', { name: 'Confirm approval', exact: true })).toBeEnabled();
  const approvalRequest = page.waitForRequest(row => row.url().endsWith('/review') && row.method() === 'POST');
  await expect(page.getByRole('button', { name: 'Create replacement', exact: true })).toHaveCount(0);
  await approval.getByRole('button', { name: 'Confirm approval', exact: true }).click();
  expect((await approvalRequest).postDataJSON()).toMatchObject({
    proposal_id: before.proposal.id, generation: before.generation, content_hash: before.proposal.content_hash,
   });
  await expect(page.getByRole('button', { name: 'Create replacement', exact: true })).toBeEnabled();
  expect((await detail()).operation).toBeNull();
  const approved = await detail();
  await ask(page, "What's still missing?");
  expect((await detail()).approval.operation_id).toBe(approved.approval.operation_id);
  await page.getByRole('button', { name: 'Create replacement', exact: true }).click();
  await page.getByRole('button', { name: 'Confirm replacement', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Replacement confirmed', exact: true })).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: 'artifacts/delivery-results/verified-delivery-workspace.png', fullPage: true });
  await expect(page.getByRole('region',{name:'Recommended next step'})).not.toContainText('refresh');
  const saved = await detail();
  expect(saved.operation.status).toBe('verified');
  expect(saved.events.filter((e: {kind: string}) => e.kind === 'executed')).toHaveLength(1);
  expect((await request.post('/api/cases/' + lyon.case_id + '/execute', { headers, data: { operation_id: approved.approval.operation_id } })).status()).toBe(409);
  expect((await detail()).operation.operation_id).toBe(saved.operation.operation_id);
});

test('queue selection is independent per browser session and split order asks for a parcel', async ({ page, browser }) => {
  await login(page);
  const counted = page.getByText('How these are counted', { exact: true });
  const definition = page.getByText(/Overdue doesn’t mean lost/);
  await expect(definition).toBeHidden();
  await counted.click();
  await expect(definition).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(definition).toBeHidden();
  await expect(counted).toBeFocused();
  await counted.click();
  await page.getByRole('heading', { name: 'Exception queue' }).click();
  await expect(definition).toBeHidden();
  const otherContext = await browser.newContext();
  const other = await otherContext.newPage();
  try {
    await login(other);
    await other.getByRole('region', { name: 'Delivery cases' }).getByRole('button', { name: /^#FR-10479/ }).click();
    await expect(other.getByTestId('selected-case')).toContainText('#FR-10479');
    const queue = page.getByRole('region', { name: 'Delivery cases', exact: true });
    await queue.getByRole('button', { name: /^#FR-10486/ }).click();
    await expect(page.getByTestId('selected-case')).toContainText('#FR-10486');
    await expect(other.getByTestId('selected-case')).not.toContainText('#FR-10486');
    await other.getByRole('button', { name: /Ask assistant/ }).click();
    await other.getByRole('button', { name: 'Remove case context' }).click();
    await expect(other.getByTestId('staff-conversation')).toContainText('Whole workspace');
    const reply = await ask(other, 'Fix this');
    expect(reply.selected_case_id).toBeNull();
    const ambiguous = await ask(other, 'Fix order SPLIT');
    expect(ambiguous.intent).toBe('clarify');
    expect(ambiguous.case_links.length).toBeGreaterThan(1);
    const alternatives=await ask(other,'Fix LYON or OVERDUE');
    expect(alternatives.intent).toBe('clarify');expect(alternatives.selected_case_id).toBeNull();
    expect(new Set(alternatives.case_links.map((r:{order_id:string})=>r.order_id))).toEqual(new Set(['LYON','OVERDUE']));
    await expect(other.getByTestId('staff-conversation')).toContainText('Whole workspace');
    await queue.getByRole('button').filter({ hasText: '#FR-10479' }).click();
    const timeline = page.getByRole('region', { name: 'Timeline', exact: true });
    await expect(timeline.getByText('Conflict', { exact: true })).toHaveCount(2);
    await expect(timeline.getByRole('region', { name: 'Parcel tracking' })).toContainText('Carriers disagree');
    await page.screenshot({ path: 'artifacts/delivery-results/staff-parcel-tracker.png', animations: 'disabled' });
    await expect(timeline).toContainText('Delivered');
    await expect(timeline).toContainText('Marked lost by carrier');
    await page.getByRole('button', { name: 'Escalate to manager' }).click();
    const escalation = page.getByRole('dialog', { name: 'Escalate to manager' });
    await expect(escalation.getByLabel('What needs checking?')).toBeVisible();
    await expect(escalation.getByRole('button', { name: 'Send to manager' })).toBeDisabled();
    await escalation.getByLabel('What needs checking?').fill('Check the carrier records.');
    await expect(escalation.getByRole('button', { name: 'Send to manager' })).toBeEnabled();
    await page.keyboard.press('Escape');
    await expect(escalation).toBeHidden();
  } finally {
    await otherContext.close();
  }
});

test('staff can read the workspace but cannot approve or execute or use another actor conversation', async ({ browser, request }) => {
  const helperPassword = process.env.COMMERCE_HELPER_PASSWORD;
  if (!helperPassword) throw new Error('Set fictional COMMERCE_HELPER_PASSWORD for real staff browser acceptance');
  const context = await browser.newContext();
  const page = await context.newPage();
  const staffHeaders = {Authorization:'Basic '+Buffer.from('staff:'+helperPassword).toString('base64')};
  try {
    await page.goto('/staff/classic');
    await page.getByLabel('Username',{exact:true}).fill('staff');
    await page.getByLabel('Password',{exact:true}).fill(helperPassword);
    await page.getByRole('button',{name:'Sign in',exact:true}).click();
    await expect(page.getByRole('region',{name:'Delivery overview'})).toBeVisible();
    const rows=await (await request.get('/api/cases',{headers})).json();
    const lyon=rows.find((r:{order_id:string})=>r.order_id==='LYON');
    await page.getByRole('button', {name:'All',exact:true}).click();
    await page.getByRole('button').filter({hasText:'#FR-10482'}).first().click();
    await expect(page.getByRole('button',{name:'Approve replacement',exact:true})).toHaveCount(0);
    await expect(page.getByRole('button',{name:'Create replacement',exact:true})).toHaveCount(0);
    expect((await request.post('/api/cases/'+lyon.id+'/execute',{headers:staffHeaders,data:{operation_id:'forbidden'}})).status()).toBe(403);
    expect((await request.post('/api/cases/'+lyon.id+'/review',{headers:staffHeaders,data:{generation:1,proposal_id:'forbidden',content_hash:'0'.repeat(64),decision:'approve'}})).status()).toBe(403);
    const conversation=await (await request.post('/api/conversations',{headers,data:{}})).json();
    expect((await request.post('/api/conversations/'+conversation.id+'/messages',{headers:staffHeaders,data:{message:'status',request_id:'other-actor'}})).status()).toBe(404);
    const foreign=process.env.COMMERCE_FOREIGN_CASE_ID;
    if (!foreign) throw new Error('Run isolated commerce_delivery_browser.py to supply a real foreign-store case');
    expect((await request.get('/api/cases/'+foreign,{headers:staffHeaders})).status()).toBe(404);
    const own=await (await request.post('/api/conversations',{headers:staffHeaders,data:{}})).json();
    expect((await request.post('/api/conversations/'+own.id+'/select',{headers:staffHeaders,data:{case_id:foreign}})).status()).toBe(404);
  } finally { await context.close(); }
});


test('rules refresh preserves historical findings and a superseded dialog cannot approve', async ({ page, request }) => {
  const id=process.env.COMMERCE_STALE_CASE_ID;
  if (!id) throw new Error('Run commerce_delivery_browser.py for the persisted stale-evidence fixture');
  await login(page,'/staff/classic#case='+id);
  const before=await (await request.get('/api/cases/'+id,{headers})).json();
  expect((await ask(page,"What's still missing?")).evidence_current).toBe(false);
  await expect(page.getByRole('button',{name:'Approve replacement',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'Check again',exact:true}).click();
  const detail=async()=> (await request.get('/api/cases/'+id,{headers})).json();
  await expect.poll(async()=> (await detail()).generation,{timeout:30_000}).toBeGreaterThan(before.generation);
  await expect(page.getByRole('button',{name:'Approve replacement',exact:true})).toBeEnabled({timeout:30_000});
  const current=await detail();
  expect(current.proposal.id).not.toBe(before.proposal.id);
  expect(current.shipment_investigation.historical).toBe(true);
  expect(current.shipment_investigation.evidence_current).toBe(false);
  await expect(page.getByText('Use these order checks for the current proposal. Earlier investigation results are no longer current.',{exact:true})).toBeVisible();
  const reply=await ask(page,"What's still missing?");
  expect(reply.evidence_current).toBe(true);expect(reply.proposal_id).toBe(current.proposal.id);
  await page.getByRole('button',{name:'Approve replacement',exact:true}).click();
  const oldApproval=page.getByRole('dialog');
  await expect(oldApproval).not.toContainText(current.proposal.id);
  const queued=await request.post('/api/cases/'+id+'/investigate',{headers,data:{}});
  expect(queued.status()).toBe(202);
  await expect.poll(async()=> (await detail()).generation,{timeout:30_000}).toBeGreaterThan(current.generation);
  const refreshed=await detail();
  expect(refreshed.status).toBe('awaiting_review');
  expect(refreshed.proposal.id).not.toBe(current.proposal.id);
  const attempted=page.waitForResponse(response=>response.url().endsWith('/api/cases/'+id+'/review') && response.request().method()==='POST');
  await oldApproval.getByRole('button',{name:'Confirm approval',exact:true}).click();
  const rejected = await attempted;
  expect(rejected.status()).toBe(409);
  expect(rejected.request().postDataJSON()).toMatchObject({
    proposal_id: current.proposal.id, generation: current.generation,
  });
  await expect(page.getByRole('alert')).toBeVisible();
  expect((await detail()).approval).toBeNull();
  expect((await detail()).operation).toBeNull();
  await page.getByRole('button',{name:'Refresh case',exact:true}).click();
  await page.getByRole('button',{name:'Approve replacement',exact:true}).click();
  const freshApproval = page.waitForRequest(row => row.url().endsWith('/review') && row.method() === 'POST');
  await page.getByRole('button',{name:'Confirm approval',exact:true}).click();
  expect((await freshApproval).postDataJSON()).toMatchObject({
    proposal_id: refreshed.proposal.id, generation: refreshed.generation,
  });
  await expect(page.getByRole('button',{name:'Create replacement',exact:true})).toBeEnabled();
  const approved=await detail();
  await ask(page,'status');
  expect((await detail()).approval.operation_id).toBe(approved.approval.operation_id);
});

for (const scenario of [
  {
    slug: 'HISTORY', variant: 'shirt-blue-M', status: 'needs_review',
    reason: 'We need the full refund and replacement history before continuing.',
    requirement: 'no_previous_compensation', value: null,
  },
  {
    slug: 'STOCK', variant: 'shirt-red-M', status: 'blocked',
    reason: 'There are not enough items available for this replacement.',
    requirement: 'stock_available', value: false,
  },
]) {
  test(`ORD-${scenario.slug} shows "${scenario.status}" without offering a replacement`, async ({ page, request }) => {
    const opened = await request.post('/api/cases', { headers, data: {
      order_id: 'ORD-' + scenario.slug, shipment_id: 'SHIP-' + scenario.slug, items: { [scenario.variant]: 1 },
    } });
    expect(opened.status()).toBe(201);
    const { id } = await opened.json();
    await login(page, '/staff/classic#case=' + id);
    const selected = page.getByRole('region', { name: 'Selected case', exact: true });
    await selected.getByRole('button', { name: 'Investigate shipment', exact: true }).click();
    await expect(selected.getByRole('heading', { name: 'Can’t propose a fix yet' })).toBeVisible({ timeout: 30_000 });
    await expect(selected.getByText(scenario.reason)).toBeVisible();
    await expect(selected.getByRole('button', { name: 'Approve replacement', exact: true })).toHaveCount(0);
    await expect(selected.getByRole('button', { name: 'Create replacement', exact: true })).toHaveCount(0);
    const detail = await (await request.get('/api/cases/' + id, { headers })).json();
    expect(detail.status).toBe(scenario.status);
    expect(detail.assessment.facts[scenario.requirement]).toBe(scenario.value);
    expect(detail.proposal).toBeNull();
    expect(detail.operation).toBeNull();
  });
}

test('staff cannot switch cases while an order check is pending', async ({ page }) => {
  await login(page);
  const queue = page.getByRole('region', { name: 'Delivery cases', exact: true });
  const selection = page.getByTestId('selected-case');
  // The workspace opens the first case on its own; a late answer for it must not overwrite the
  // person's click, so wait until that initial selection has loaded before choosing another.
  await expect(selection).toHaveAttribute('data-case-id', /CASE-/);
  await expect(selection).not.toContainText('Loading case');
  await queue.getByRole('button', { name: /^#FR-10486/ }).click();
  await expect(selection).toContainText('#FR-10486');
  let release!: () => void;
  let entered!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const intercepted = new Promise<void>(resolve => { entered = resolve; });
  await page.route('**/api/conversations/*/messages', async route => {
    entered();
    await held;
    await route.continue();
  });
  try {
    await page.getByRole('button', { name: 'Investigate shipment', exact: true }).click();
    await intercepted;
    await expect(queue.getByRole('button').filter({ hasText: '#FR-10479' })).toBeDisabled();
    await expect(selection).toContainText('#FR-10486');
  } finally {
    release();
  }
});

test('deliveries has one case list and a responsive keyboard-accessible assistant', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await login(page, '/staff/classic');
  const cases = page.getByRole('region', { name: 'Delivery cases' });
  const detail = page.getByRole('region', { name: 'Selected case' });
  const chat = page.getByTestId('staff-conversation');
  const launcher = page.getByRole('button', { name: /Ask assistant/ });
  const screenshots = process.env.STAFF_SCREENSHOTS;
  await expect(page.getByRole('region', { name: 'Delivery cases' })).toHaveCount(1);
  await expect(detail.getByRole('heading', { name: /^#FR-/ }).first()).toBeVisible();
  await expect(chat).toBeHidden();
  const search = page.getByRole('searchbox', { name: 'Search order, parcel or customer' });
  await search.fill('#FR-10479');
  await expect(cases.locator('.staff-case-rows button')).toHaveCount(1);
  await expect(detail.getByRole('heading', { name: '#FR-10479' })).toBeVisible();
  await search.clear();
  const conflict = cases.getByRole('button', { name: /^#FR-10479/ });
  await conflict.focus();
  await page.keyboard.press('ArrowDown');
  await expect(conflict).not.toBeFocused();
  await conflict.click();
  await expect(detail.getByRole('heading', { name: '#FR-10479' })).toBeVisible();
  await expect(conflict).toBeEnabled();
  if (screenshots) await page.screenshot({ path: screenshots + '/deliveries-closed.png', animations: 'disabled' });

  await page.keyboard.press('Control+j');
  await expect(chat.getByRole('textbox', { name: 'Message' })).toBeFocused();
  await expect(chat).toContainText('Case #FR-10479');
  const content = (await detail.boundingBox())!;
  const assistant = (await chat.boundingBox())!;
  expect(content.x + content.width).toBeLessThanOrEqual(assistant.x);
  if (screenshots) await page.screenshot({ path: screenshots + '/deliveries-assistant.png', animations: 'disabled' });
  await chat.getByRole('button', { name: 'Remove case context' }).click();
  await expect(chat).toContainText('Whole workspace');
  await expect(detail.getByRole('heading', { name: '#FR-10479' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(launcher).toBeFocused();

  await page.setViewportSize({ width: 1080, height: 900 });
  await expect(cases).toBeVisible();
  await expect(detail).toBeVisible();
  await detail.getByRole('button', { name: 'Ask about this case' }).click();
  await expect(chat).toBeVisible();
  expect(await chat.evaluate(element => getComputedStyle(element).position)).toBe('fixed');
  if (screenshots) {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: screenshots + '/deliveries-1080.png', animations: 'disabled' });
  }
  await chat.getByRole('button', { name: 'Close chat' }).click();
  await page.setViewportSize({ width: 760, height: 900 });
  await expect(cases).toBeVisible();
  await expect(detail).toBeVisible();
  await conflict.click();
  await expect(cases).toBeVisible();
  await expect(detail).toBeVisible();
  await expect(detail.getByRole('region', { name: 'Timeline' })).toBeVisible();
  if (screenshots) await page.screenshot({ path: screenshots + '/deliveries-narrow.png', animations: 'disabled' });
  await detail.getByRole('button', { name: 'Ask about this case' }).click();
  await expect(chat).toContainText('Case #FR-10479');
  await chat.getByRole('button', { name: 'Close chat' }).click();
  await expect(detail).toBeVisible();
});

test('the staff assistant shows progress and partial text in the shared chat', async ({ page }) => {
  await login(page);
  await page.evaluate(() => {
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      if (typeof input !== 'string' || !input.endsWith('/messages')) return originalFetch(input, init);
      return new Response(new ReadableStream({
        start(controller) {
          Object.assign(window, {
            pushStaffChatEvent(kind: string, payload: unknown) {
              controller.enqueue(new TextEncoder().encode('event: ' + kind + '\ndata: ' + JSON.stringify(payload) + '\n\n'));
            },
          });
        },
      }), { headers: { 'Content-Type': 'text/event-stream' } });
    };
  });
  const push = (kind: string, payload: unknown) => page.evaluate(([kind, payload]) => {
    (window as unknown as { pushStaffChatEvent: (kind: string, payload: unknown) => void }).pushStaffChatEvent(kind, payload);
  }, [kind, payload] as const);
  await page.getByRole('button', { name: /Ask assistant/ }).click();
  const panel = page.getByTestId('staff-conversation');
  await panel.getByLabel('Message', { exact: true }).fill('hi');
  await panel.getByRole('button', { name: 'Send message' }).click();
  await expect(panel.locator('.support-working .support-dots')).toBeVisible();
  await push('progress', 'Checking how I can help');
  await expect(panel.locator('.support-shimmer')).toHaveText('Checking how I can help');
  await push('text', 'I can help');
  await expect(panel.locator('.support-caret')).toBeVisible();
  await push('reply', { intent: 'help', text: 'I can help with deliveries.', selected_case_id: null });
  await expect(panel.getByRole('log')).toContainText('I can help with deliveries.');
  await expect(panel.locator('.support-working, .support-caret')).toHaveCount(0);
});

test('queue and case keep a 24px gap as the available width changes', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 960 });
  await login(page, '/staff/classic');
  const grid = page.locator('.staff-case-grid');
  const snapshots = process.env.STAFF_SCREENSHOTS;
  const widths = [1600, 1440, 1360, 1350, 1100, 1081, 1080, 1000, 999, 900, 760, 673, 651, 650, 390, 380];
  for (const assistantOpen of [false, true]) {
    if (assistantOpen) await page.getByRole('button', { name: /Ask assistant/ }).click();
    for (const width of widths) {
      await page.setViewportSize({ width, height: 960 });
      const layout = await grid.evaluate(node => {
        const queue = node.querySelector('.staff-case-list')!;
        const detail = node.querySelector('.staff-case-detail')!;
        const tabs = node.querySelector('.staff-case-tabs')!;
        const a = queue.getBoundingClientRect();
        const b = detail.getBoundingClientRect();
        const horizontal = b.x > a.x;
        return {
          horizontal, gap: horizontal ? b.left - a.right : b.top - a.bottom,
          caseWidth: b.width, pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
          tabsOverflow: tabs.scrollWidth > tabs.clientWidth,
          tabsFit: Array.from(tabs.querySelectorAll('button')).every(button => button.scrollWidth <= button.clientWidth),
        };
      });
      const label = width + 'px, assistant ' + (assistantOpen ? 'open' : 'closed');
      expect(layout.gap, label).toBeCloseTo(24, 0);
      expect(layout.pageOverflow, label).toBeLessThanOrEqual(0);
      expect(layout.tabsOverflow, label).toBe(false);
      expect(layout.tabsFit, label).toBe(true);
      if (width < 1000) expect(layout.horizontal, label).toBe(false);
      if (assistantOpen && layout.horizontal) expect(layout.caseWidth, label).toBeGreaterThanOrEqual(520);
      if (snapshots && !assistantOpen && [1440, 1100, 900, 390].includes(width)) {
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.screenshot({ path: snapshots + '/queue-' + width + '.png', fullPage: true, animations: 'disabled' });
      }
    }
  }
  await page.getByRole('button', { name: 'Close chat' }).click();
  const queue = page.locator('.staff-case-list');
  const setQueueWidth = (width: string) => queue.evaluate((node, value) => { (node as HTMLElement).style.width = value; }, width);
  await setQueueWidth('300px');
  await expect(page.getByRole('button', { name: 'Needs action', exact: true })).toBeVisible();
  await setQueueWidth('299px');
  await expect(page.getByRole('button', { name: 'To do', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Needs action', exact: true })).toHaveCount(0);
});

test('staff verifies a delivered item problem, then approves and confirms its refund separately', async ({ page, request }) => {
  const cases = await (await request.get('/api/exceptions', { headers })).json();
  const delivered = cases.find((row: { order_id: string }) => row.order_id === 'NONRECEIPT');
  expect(delivered).toBeTruthy();
  await login(page, '/staff/classic#case=' + delivered.case_id);
  const panel = page.getByTestId('selected-case');
  await expect(panel).toHaveAttribute('data-case-id', delivered.case_id);
  await panel.getByText('Verify an item problem', { exact: true }).click();
  await panel.getByLabel('Verified issue').selectOption('wrong_item');
  const verification = page.waitForResponse(response => response.url().endsWith('/resolution-verification'));
  await panel.getByRole('button', { name: 'Record verified issue' }).click();
  expect((await verification).ok()).toBeTruthy();
  await panel.getByRole('button', { name: 'Check available options' }).click();
  await panel.getByRole('button', { name: /Propose refund/ }).click();
  await panel.getByRole('button', { name: 'Approve refund', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('Approve this refund?');
  const review = page.waitForResponse(response => response.url().endsWith('/review') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Confirm approval', exact: true }).click();
  expect((await review).ok()).toBeTruthy();
  const before = await (await request.get('/api/cases/' + delivered.case_id, { headers })).json();
  expect(before.status).toBe('approved');
  expect(before.operation).toBeNull();
  await panel.getByRole('button', { name: 'Confirm refund', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm refund', exact: true }).click();
  await expect(panel.getByRole('heading', { name: 'Resolution confirmed' })).toBeVisible({ timeout: 30000 });
  const executed = await (await request.get('/api/cases/' + delivered.case_id, { headers })).json();
  expect(executed.operation.resolution).toEqual({ action: 'refund', amount_minor: 2900 });
});
