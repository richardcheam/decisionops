import { expect, test } from '@playwright/test';
import { chatResponse, observeChatResponses } from '../test-support/chat-response';

const origin = process.env.COMMERCE_PUBLIC_REHEARSAL_URL;
const order = '#FR-10501';

test('public visitor reports a parcel and sees its approved replacement', async ({ browser }) => {
  test.skip(!origin, 'Run against the isolated production Compose rehearsal.');
  test.setTimeout(120_000);
  const visitor = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: true });
  const outsider = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: true });
  try {
    expect((await outsider.request.get('/api/session')).status()).toBe(401);
    const staff = await visitor.newPage();
    await staff.goto('/');
    await staff.getByRole('button', { name: 'Try demo', exact: true }).click();
    await staff.waitForURL('**/copilot');
    // The demo opens the Copilot: the staff side of this journey is the Copilot.
    await staff.getByRole('button', { name: 'What needs my attention today?' }).click();
    await expect(staff.getByRole('region', { name: 'Open exceptions' })).toContainText(order.slice(1), { timeout: 30_000 });

    const customer = await visitor.newPage();
    await customer.goto('/customer');
    await expect(customer.getByRole("button", { name: "Describe a delivery problem" })).toHaveCount(0);
    await customer.getByRole('button', { name: 'Open order ' + order }).click();
    const support = customer.getByRole('button', { name: 'Ask assistant' });
    if (await support.getAttribute('aria-expanded') === 'false') await support.click();
    await observeChatResponses(customer);
    await customer.getByLabel('Your message').fill('My parcel never arrived. Please report it missing.');
    const sent = customer.waitForResponse(response => /\/customer-api\/conversations\/[^/]+\/messages$/.test(response.url()) && response.request().method() === 'POST');
    await customer.getByRole('button', { name: 'Send message', exact: true }).click();
    const response = await sent;
    expect(response.ok()).toBe(true);
    const {case_id: caseId} = await chatResponse(customer, response);
    expect(caseId).toBeTruthy();
    await expect(customer.getByRole('log')).toContainText(/case|reported/i);
    await customer.getByRole('button', { name: 'My cases', exact: true }).click();

    await expect(customer.getByRole('region', { name: 'Your case updates' })).toContainText(caseId);
    expect((await outsider.request.post('/demo-api/session', { headers: { Origin: origin! }, data: {} })).status()).toBe(201);
    expect((await outsider.request.get('/api/cases/' + caseId)).status()).toBe(404);

    await staff.getByLabel('Message the agent').fill('Investigate ' + order.slice(1));
    await staff.keyboard.press('Enter');
    const proposal = staff.getByRole('region', { name: 'Proposal ' + order.slice(1) });
    await expect(proposal).toBeVisible({ timeout: 60_000 });
    const path = '/api/cases/' + caseId;
    const before = await (await visitor.request.get(path)).json();
    expect(before.approval).toBeNull();
    expect(before.operation).toBeNull();
    const approval = staff.waitForRequest(request => request.url().endsWith('/review') && request.method() === 'POST');
    await proposal.getByRole('button', { name: 'Approve this exact proposal' }).click();
    expect((await approval).postDataJSON()).toMatchObject({
      proposal_id: before.proposal.id,
      generation: before.generation,
      content_hash: before.proposal.content_hash,
    });
    await expect(proposal).toContainText('Approved by you');
    expect((await (await visitor.request.get(path)).json()).operation).toBeNull();
    await proposal.getByRole('button', { name: /Confirm and create/ }).click();
    await expect(proposal).toContainText('Replacement created', { timeout: 45_000 });
    await expect(customer.getByRole('region', { name: 'Your case updates' })).toContainText(/replacement.*created/i, { timeout: 20_000 });
    const final = await (await visitor.request.get(path)).json();
    expect((await visitor.request.post(path + '/execute', {
      headers: { Origin: origin! }, data: { operation_id: final.operation.operation_id },
    })).status()).toBe(409);
  } finally {
    for (const context of [visitor, outsider]) {
      await context.request.delete('/demo-api/session', { headers: { Origin: origin! }, data: {} }).catch(() => undefined);
      await context.close();
    }
  }
});
