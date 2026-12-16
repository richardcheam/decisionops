import { expect, test, type Page } from '@playwright/test';
import { mockApi } from './fixtures';

// "all replies look good can you send them?": the agent hands the drafts back. One press sends them, each only if it
// still says what the person saw; nothing is sent before the press.
const HASH_A = 'a'.repeat(64);
const HASH_B = 'b'.repeat(64);
const draft = (case_id: string, order: string, customer: string, content_hash: string) => ({
  type: 'draft', kind: 'customer_reply', case_id, order, customer, text: `Hello ${customer}, we are checking your parcel.`,
  conflict_question: false, content_hash, can_send: true, source: 'fixed template',
});

async function open(page: Page) {
  await mockApi(page);
  const calls: { path: string; body: any }[] = [];
  await page.route('**/api/conversations/*/copilot', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
    text: "I can't send them myself. Here are the 2 drafts again. Nothing is sent until you press Send all (2) or Send on one of them.",
    tools: [], chooser: 'refused', guide: 'hand_back', suggestions: [], activity: [],
    cards: [draft('CASE-A', 'FR-10508', 'Yanis', HASH_A), draft('CASE-B', 'FR-10501', 'Camille', HASH_B),
      { type: 'send_all', count: 2, items: [
        { case_id: 'CASE-A', order: 'FR-10508', content_hash: HASH_A }, { case_id: 'CASE-B', order: 'FR-10501', content_hash: HASH_B }] }],
  }) }));
  await page.route('**/api/copilot/send-drafts', route => { calls.push({ path: 'send-drafts', body: route.request().postDataJSON() });
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ results: [
      { case_id: 'CASE-A', status: 'sent' }, { case_id: 'CASE-B', status: 'changed' }] }) }); });
  await page.route('**/api/cases/*/customer-replies', route => { calls.push({ path: 'customer-replies', body: route.request().postDataJSON() });
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'sent' }) }); });
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Message the agent').fill('all replies look good can you send them?');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Send all replies' })).toBeVisible();
  return calls;
}

test('send all: nothing is sent before the press; each draft goes with its hash; a changed one is reported', async ({ page }) => {
  const calls = await open(page);
  expect(calls).toEqual([]);
  const card = page.getByRole('region', { name: 'Send all replies' });
  await expect(card.getByRole('button', { name: 'Send all (2)' })).toBeVisible();
  // Each draft still has its own Send.
  await expect(page.getByRole('region', { name: 'Reply FR-10508' }).getByRole('button', { name: 'Send reply' })).toBeVisible();
  await card.getByRole('button', { name: 'Send all (2)' }).click();
  await expect(card.getByRole('status')).toContainText('1 of 2 sent');
  await expect(card.getByRole('alert')).toContainText('FR-10501: this reply changed, so it was not sent');
  expect(calls).toEqual([{ path: 'send-drafts', body: { drafts: [{ case_id: 'CASE-A', content_hash: HASH_A }, { case_id: 'CASE-B', content_hash: HASH_B }] } }]);
});

test('Send on one draft uses the same identity as Send all, and an edited draft gets its own', async ({ page }) => {
  const calls = await open(page);
  const reply = page.getByRole('region', { name: 'Reply FR-10508' });
  await reply.getByRole('button', { name: 'Send reply' }).click();
  await expect(reply.getByRole('status')).toContainText('Sent');
  expect(calls[0].body.request_id).toBe('draft-' + HASH_A.slice(0, 48));
  const other = page.getByRole('region', { name: 'Reply FR-10501' });
  await other.getByRole('textbox').fill('A reply the person edited.');
  await other.getByRole('button', { name: 'Send reply' }).click();
  await expect(other.getByRole('status')).toContainText('Sent');
  expect(calls[1].body.request_id).not.toBe('draft-' + HASH_B.slice(0, 48));
  expect(calls[1].body.message).toBe('A reply the person edited.');
});
