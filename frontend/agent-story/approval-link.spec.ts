import { expect, test } from '@playwright/test';

// Part of the agent stories (scripts/commerce_agent_stories.py): an approver opens the one-time
// link an assistant handed over, in a real browser, and approves. Opening the link approves nothing.
const link = process.env.APPROVAL_LINK;
const username = process.env.COMMERCE_STAFF_USERNAME || 'operator';
const password = process.env.COMMERCE_STAFF_PASSWORD;
if (!link || !password) throw new Error('Set APPROVAL_LINK and an explicit fictional COMMERCE_STAFF_PASSWORD');

test('an approver approves from the one-time link, in a browser', async ({ browser }) => {
  const context = await browser.newContext({ httpCredentials: { username, password } });
  const page = await context.newPage();
  await page.goto(link);
  await expect(page.getByRole('heading', { name: /^Approve (replace|refund)/ })).toBeVisible();
  await expect(page.getByText('Approving does not create anything')).toBeVisible();
  await page.getByRole('button', { name: 'Approve this proposal' }).click();
  await expect(page.getByRole('status')).toContainText('Approved. Nothing is created yet', { timeout: 15_000 });
  // The link is single use: a second attempt on the same page is refused.
  await page.reload();
  await expect(page.locator('body')).toContainText(/already used|already decided|changed/);
  await context.close();
});
