import { expect, test, type Locator } from '@playwright/test';
import { hiddenButtons, layoutProblems } from '../copilot-tests/layout';

const username = process.env.COMMERCE_STAFF_USERNAME || 'operator';
const password = process.env.COMMERCE_STAFF_PASSWORD;
if (!password) throw new Error('Set an explicit fictional COMMERCE_STAFF_PASSWORD');

// A photo read that fails is retried after 60 s, then after 120 s (decisionops/agents/image_reading.py), and one
// read is attempted every 20 s. The wait is longer than that whole schedule (180 s plus the spacing and the call),
// so two outages of the vision model in a row make a slow pass with a warning, not a failure. A read that comes
// after the first retry delay is reported as a warning in the run output.
const PHOTO_READ_WAIT = 270_000;
const FIRST_RETRY_MS = 60_000;
async function photoRead(locator: Locator, text: string) {
  const started = Date.now();
  await expect(locator).toContainText(text, { timeout: PHOTO_READ_WAIT });
  const waited = Date.now() - started;
  if (waited > FIRST_RETRY_MS) {
    console.log(`WARNING: a photo read took ${Math.round(waited / 1000)} s, so the vision model was busy and a retry was needed`);
  }
}

test('the demo story runs end to end in the staff workspace', async ({ page }) => {
  const failures: string[] = [];
  // /demo-api/session answers 404 outside demo mode by design: that is how the app detects it.
  page.on('response', response => { if (response.status() >= 400 && new URL(response.url()).pathname !== '/demo-api/session') failures.push(`${response.status()} ${new URL(response.url()).pathname}`); });
  page.on('console', message => { if (message.type() === 'error' && !/Failed to load resource/.test(message.text())) failures.push(message.text()); });
  const started = Date.now();
  await page.goto('/copilot');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password!);
  await page.getByRole('button', { name: 'Sign in' }).click();
  const send = async (text: string) => {
    await page.getByLabel('Message the agent').fill(text);
    await page.keyboard.press('Enter');
  };

  // 1. What needs my attention today?
  await page.getByRole('button', { name: 'What needs my attention today?' }).click();
  await expect(page.getByRole('region', { name: 'Open exceptions' })).toContainText('Lost');

  // 2. Investigate FR-10501, then approve and confirm as two separate actions.
  await page.getByRole('button', { name: 'Investigate FR-10501' }).click();
  // The workspace opens the case in the middle pane; the Copilot panel only links to it.
  const pane = page.getByRole('article', { name: 'Case FR-10501' });
  const proposal = pane.getByRole('region', { name: 'Proposal FR-10501' });
  await expect(proposal).toBeVisible({ timeout: 45_000 });
  await expect(pane.getByRole('region', { name: 'Eligibility' })).toContainText('checked in code');
  await expect(pane.getByTestId('policy-citation')).toBeVisible();
  await expect(page.locator('.ws-row[data-case="FR-10501"]')).toContainText(/Proposal ready|Needs you/);
  await expect(page.locator('.ws-activity')).toContainText('step');
  const confirm = proposal.getByRole('button', { name: /Confirm and create/ });
  await expect(confirm).toBeDisabled();
  await proposal.getByRole('button', { name: 'Approve this exact proposal' }).click();
  await expect(proposal).toContainText('Approved by you');
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(proposal).toContainText('Replacement created', { timeout: 45_000 });
  await expect(page.locator('.ws-row[data-case="FR-10501"]')).toContainText('Resolved', { timeout: 30_000 });

  // 3. Handle the simple lost-parcel cases. The card is a guided path: follow its next
  //    action until every proposal is created or explicitly left with a person.
  await send('Handle the simple lost-parcel cases');
  const batch = page.getByRole('region', { name: 'Batch' });
  const done = batch.getByRole('button', { name: 'Draft customer replies and carrier claims' });
  const steps: string[] = [];
  for (let attempt = 0; attempt < 16 && !(await done.isVisible()); attempt++) {
    await expect(batch).not.toContainText(/Checking \d|Creating \d|Approving…|Confirming…|Checking…|The policy is approving/, { timeout: 90_000 });
    if (await done.isVisible()) break;
    const next = [
      batch.getByRole('button', { name: /^Confirm and create/ }),
      batch.getByRole('button', { name: /^Approve (all \d+|FR-\d+)$/ }),
      batch.getByRole('button', { name: 'Check the missing conditions' }),
    ];
    let clicked = false;
    for (const button of next) {
      if (await button.isVisible() && await button.isEnabled()) {
        steps.push((await button.textContent()) ?? '');
        await button.click();
        clicked = true;
        break;
      }
    }
    if (!clicked) await page.waitForTimeout(1000);  // The policy may still be inside its undo window.
  }
  await expect(done).toBeVisible();
  await expect(batch).toContainText('Created');
  console.log(JSON.stringify({ batch_steps: steps }));

  // 4. Why is FR-10508 different?
  await send('Why is FR-10508 different?');
  const conflict = page.getByRole('region', { name: 'Conflict FR-10508' });
  await expect(conflict).toContainText('What to verify');
  // The customer's photo and the carrier's proof of delivery, each under its own source.
  await expect(conflict.getByLabel('Customer photo (parcel label)')).toBeVisible({ timeout: 90_000 });
  await expect(conflict.getByLabel('Carrier photo (proof of delivery)')).toBeVisible({ timeout: 90_000 });
  await expect(conflict.getByLabel('Carrier proof of delivery', { exact: true })).toContainText('carrier record');
  // The model only transcribes the address; code compares it with the order and flags the carrier's photo.
  // Needs a vision model, so only in a live run (COMMERCE_STORY_PHOTO_READS=1).
  if (process.env.COMMERCE_STORY_PHOTO_READS === '1') {
    await photoRead(conflict.getByLabel('Carrier photo (proof of delivery)'), 'different from the order address');
    await expect(conflict.getByLabel('Carrier photo (proof of delivery)')).toContainText('code-verified');
    await photoRead(conflict.getByLabel('Customer photo (parcel label)'), 'same as the order address');
  }
  // Staff do not upload evidence: the only photo action is to ask the customer, one press.
  // Each decision is the person's and asks for its own confirmation first.
  expect(await conflict.getByRole('button').allTextContents()).toEqual(['Ask the customer for a photo', 'Escalate this case']);
  await conflict.getByRole('button', { name: 'Ask the customer for a photo' }).click();
  await conflict.getByRole('button', { name: 'Send the request' }).click();
  await expect(conflict.getByText('Done')).toBeVisible();

  // 5. Reply to the customers and file the carrier claim.
  await send('Reply to the customers and file the carrier claim');
  const replies = page.getByRole('region', { name: 'Replies to send' });
  const reply = replies.getByRole('region', { name: 'Reply FR-10508' });
  await reply.getByRole('button', { name: 'Send reply' }).click();
  await expect(reply).toContainText('Sent');
  const claim = replies.getByRole('region', { name: 'Carrier claim FR-10501' });
  await claim.getByRole('button', { name: 'File claim' }).click();
  await expect(claim).toContainText('Filed with the fictional carrier');

  expect(await layoutProblems(page)).toEqual([]);
  expect(await hiddenButtons(page, '.ws-pane')).toEqual([]);
  expect(failures).toEqual([]);
  console.log(JSON.stringify({ story_seconds: Math.round((Date.now() - started) / 1000) }));
});
