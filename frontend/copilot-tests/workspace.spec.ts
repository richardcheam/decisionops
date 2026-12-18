import { expect, test, type Page } from '@playwright/test';
import { evidence, investigation, mockApi, proposal, queueRows } from './fixtures';
import { hiddenButtons, layoutProblems } from './layout';
import { expectStableShot } from './stable-shot';

const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };

async function open(page: Page) {
  await mockApi(page);
  await page.clock.setFixedTime(new Date('2026-12-09T10:00:00Z'));
  await page.goto('/staff');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('navigation', { name: 'Queue' })).toBeVisible();
}
const queue = (page: Page) => page.getByRole('navigation', { name: 'Queue' });
const pick = (page: Page, order: string) => page.locator(`[data-case="${order}"]`).click();

for (const [device, viewport] of Object.entries(VIEWPORTS)) {
  test.describe(device, () => {
    test.use({ viewport });

    test(`the queue groups cases and shows one status chip each (${device})`, async ({ page }) => {
      await open(page);
      for (const group of ['Lost · 3', 'Late · 1', 'Not received · 1', 'Evidence conflict · 1']) await expect(queue(page).getByRole('heading', { name: group })).toBeVisible();
      for (const chip of ['Needs you', 'Investigating', 'Proposal ready', 'Waiting', 'Resolved']) await expect(queue(page).getByText(chip, { exact: true }).first()).toBeVisible();
      await expect(queue(page).getByText('6 open')).toBeVisible();
      expect(await layoutProblems(page)).toEqual([]);
      if (device === 'mobile') await expectStableShot(page, queue(page), 'workspace-queue-mobile.png');
    });

    test(`frame 1: a case with the proposal waiting for approval (${device})`, async ({ page }) => {
      await open(page);
      await pick(page, 'FR-10501');
      const pane = page.getByRole('article', { name: 'Case FR-10501' });
      await expect(pane.getByRole('heading', { name: /FR-10501/ })).toBeVisible();
      await expect(pane.getByRole('region', { name: 'Eligibility' })).toContainText('7 of 7 met');
      await expect(pane.getByRole('region', { name: 'Eligibility' })).toContainText('7 conditions, checked in code');
      await expect(pane.getByRole('region', { name: 'Proposal', exact: true })).toContainText('Proposed after the investigation');
      await expect(pane.getByRole('region', { name: 'Proposal', exact: true })).toContainText('Replacement and returns policy');
      await expect(pane.getByRole('button', { name: 'Approve this exact proposal' })).toBeEnabled();
      await expect(pane.getByRole('button', { name: /Confirm and create/ })).toBeDisabled();
      await expect(pane).not.toContainText(/CASE-\d/);
      expect(await layoutProblems(page)).toEqual([]);
      expect(await hiddenButtons(page)).toEqual([]);
      await expectStableShot(page, pane, `workspace-case-${device}.png`);
    });

    test(`frame 4: a resolved case keeps the customer reply and carrier claim drafts (${device})`, async ({ page }) => {
      await open(page);
      await pick(page, 'FR-10504');
      const pane = page.getByRole('article', { name: 'Case FR-10504' });
      await expect(pane.getByText(/^Resolved\. A replacement/)).toBeVisible();
      await expect(pane.getByRole('button', { name: 'Approve this exact proposal' })).toHaveCount(0);
      await expect(pane.locator('.ws-eyebrow', { hasText: 'Customer reply' })).toBeVisible();
      await expect(pane.locator('.ws-eyebrow', { hasText: 'Carrier claim' })).toBeVisible();
      await expect(pane.getByText("Built by code from the case's records").first()).toBeVisible();
      expect(await layoutProblems(page)).toEqual([]);
      await expectStableShot(page, pane, `workspace-resolved-${device}.png`);
    });

    test(`frame 5: a conflict shows both sides and each decision asks for its own confirmation (${device})`, async ({ page }) => {
      const posts: string[] = [];
      await open(page);
      page.on('request', request => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); });
      await pick(page, 'FR-10508');
      const pane = page.getByRole('article', { name: 'Case FR-10508' });
      await expect(pane.getByRole('region', { name: 'Carrier says' })).toContainText('Reception desk, Saint-Denis');
      await expect(pane.getByRole('region', { name: 'Customer says' })).toContainText('9 rue des Lilas, Saint-Denis');
      await expect(pane.getByText('Addresses differ')).toBeVisible();
      await expect(pane.getByRole('region', { name: 'What to verify' }).getByRole('checkbox')).toHaveCount(3);
      expect(await layoutProblems(page)).toEqual([]);
      await expectStableShot(page, pane, `workspace-conflict-${device}.png`);
      await pane.getByRole('button', { name: 'Ask the customer for a photo' }).click();
      expect(posts).toEqual([]);
      await pane.getByRole('button', { name: 'Send the request' }).click();
      await expect(pane.getByText('Done')).toBeVisible();
      expect(posts).toEqual(['/api/cases/CASE-8/ask-customer-photo']);
      await pane.getByRole('button', { name: 'Escalate this case' }).click();
      await expect(pane.getByRole('button', { name: 'Confirm escalation' })).toBeDisabled();
      await pane.getByLabel('Reason').fill('Needs the carrier dispute desk');
      await pane.getByRole('button', { name: 'Confirm escalation' }).click();
      expect(posts).toContain('/api/cases/CASE-8/escalate');
    });

    test(`frame 6: replies to send, sent only when the person presses Send all (${device})`, async ({ page }) => {
      const posts: string[] = [];
      await open(page);
      page.on('request', request => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); });
      if (device === 'mobile') await page.getByRole('button', { name: 'Ask Copilot' }).click();
      await page.getByLabel('Message the agent').fill('Draft the replies');
      await page.getByRole('button', { name: 'Send', exact: true }).click();
      const section = page.getByRole('region', { name: 'Replies to send' });
      if (device === 'mobile') await page.getByRole('button', { name: 'Collapse the Copilot' }).click();
      await expect(section).toContainText('3 drafts');
      await expect(section.getByRole('button', { name: 'Send all (3)' })).toBeVisible();
      await expect(section.getByRole('button', { name: 'Send reply' })).toHaveCount(3);
      expect(posts.filter(path => path.includes('send'))).toEqual([]);
      expect(await layoutProblems(page)).toEqual([]);
      await expectStableShot(page, section, `workspace-replies-${device}.png`);
      await section.getByRole('button', { name: 'Send all (3)' }).click();
      await expect(section.getByText('3 of 3 sent').first()).toBeVisible();
      expect(posts).toContain('/api/copilot/send-drafts');
    });

    test(`a case with a failed or unchecked condition says so and offers no proposal (${device})`, async ({ page }) => {
      await open(page);
      await pick(page, 'FR-10502');
      const pane = page.getByRole('article', { name: 'Case FR-10502' });
      await expect(pane.getByRole('region', { name: 'Eligibility' })).toContainText('not checked yet');
      await expect(pane.getByRole('region', { name: 'Needs you' })).toContainText('not been checked yet, so no proposal is prepared');
      await expect(pane.getByRole('button', { name: /Approve/ })).toHaveCount(0);
    });
  });
}

test.describe('desktop panel', () => {
  test.use({ viewport: VIEWPORTS.desktop });

  test('frame 7: the Copilot collapses to a slim tab and opens again', async ({ page }) => {
    await open(page);
    await expect(page.getByRole('complementary', { name: 'Copilot' })).toBeVisible();
    await page.getByRole('button', { name: 'Collapse the Copilot' }).click();
    await expect(page.getByRole('complementary', { name: 'Copilot' })).toHaveCount(0);
    const slim = page.getByRole('button', { name: 'Open the Copilot' });
    await expect(slim).toBeVisible();
    await pick(page, 'FR-10501');
    expect(await layoutProblems(page)).toEqual([]);
    await expectStableShot(page, page.locator('#cp-root'), 'workspace-collapsed-desktop.png');
    await slim.click();
    await expect(page.getByRole('complementary', { name: 'Copilot' })).toBeVisible();
  });

  test('the header shows the store, the policy badge, the customer view and the user menu', async ({ page }) => {
    await open(page);
    const header = page.locator('.ws-header');
    await expect(header).toContainText('Maison Paris');
    await expect(header.getByRole('button', { name: /Approval policy/ })).toContainText('Test run');
    await expect(header.getByRole('link', { name: 'Customer view' })).toHaveAttribute('href', '/customer');
    await header.getByRole('button', { name: 'Account menu' }).click();
    await expect(page.getByRole('menuitem', { name: 'Integrations' })).toBeVisible();
    await expect(page.getByRole('menuitem', { name: /Trace/ })).toBeVisible();
  });

  test('frames 2 and 3: the queue and the case follow a running investigation and show what changed', async ({ page }) => {
    await open(page);
    let reads = 0;
    const running = { type: 'investigation', case_id: 'CASE-2', order: 'FR-10502', state: 'running', met: 0, conditions: 8, steps: [
      { text: 'Order specialist is reading payment and compensation history', state: 'running', parallel: true },
      { text: 'Shipment specialist is reading fulfilment and the carrier event', state: 'running', parallel: true }] };
    await page.route('**/api/copilot/queue', route => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ open: 6, groups: [], cases: queueRows.map(row => row.case_id === 'CASE-2'
      ? { ...row, chip: reads > 1 ? 'Proposal ready' : 'Investigating' } : row) }) }));
    await page.route('**/api/copilot/cases/CASE-2', route => {
      reads += 1;
      const body = reads > 1 ? { activity: {}, drafts: [], cards: [{ ...investigation, case_id: 'CASE-2', order: 'FR-10502' }, { ...evidence, case_id: 'CASE-2', order: 'FR-10502' }, { ...proposal, case_id: 'CASE-2', order: 'FR-10502' }] }
        : { activity: {}, drafts: [], cards: [running] };
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    });
    await pick(page, 'FR-10502');
    const pane = page.getByRole('article', { name: 'Case FR-10502' });
    await expect(queue(page).locator('[data-case="FR-10502"]')).toContainText('Investigating');
    await expect(pane.getByRole('region', { name: 'Eligibility' })).toContainText('Order specialist is reading');
    await expect(pane.getByRole('region', { name: 'Waiting for the checks' })).toBeVisible();
    await expect(pane.getByText(/things? changed since/)).toBeVisible({ timeout: 15000 });
    await expect(pane.getByRole('region', { name: 'Proposal', exact: true })).toContainText('Proposed after the investigation');
    await expect(queue(page).locator('[data-case="FR-10502"]')).toContainText('Proposal ready');
    await expect(pane.locator('.changed').first()).toBeVisible();
  });

  test('a Copilot turn opens the case it worked on', async ({ page }) => {
    await open(page);
    await page.getByLabel('Message the agent').fill('Investigate FR-10501');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(page.getByRole('article', { name: 'Case FR-10501' })).toBeVisible();
    await expect(page.getByRole('complementary', { name: 'Copilot' }).getByRole('button', { name: /Open FR-10501 in the workspace/ })).toBeVisible();
  });
});

test.describe('mobile', () => {
  test.use({ viewport: VIEWPORTS.mobile });
  test('the queue opens a case and Back returns to the queue', async ({ page }) => {
    await open(page);
    await pick(page, 'FR-10501');
    await expect(page.getByRole('article', { name: 'Case FR-10501' })).toBeVisible();
    await expect(queue(page)).toBeHidden();
    await page.getByRole('button', { name: 'Queue', exact: true }).click();
    await expect(queue(page)).toBeVisible();
  });
});
