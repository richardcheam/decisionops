import { expect, test, type Page } from '@playwright/test';
import { mockApi } from './fixtures';
import { hiddenButtons, layoutProblems } from './layout';
import { expectStableShot } from './stable-shot';

const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };
const CSP = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'";

async function open(page: Page) {
  const problems: string[] = [];
  page.on('console', message => { if (message.type() === 'error') problems.push(message.text()); });
  await mockApi(page);
  // A fixed clock keeps the undo countdown stable in screenshots.
  await page.clock.setFixedTime(new Date('2026-12-09T10:00:00Z'));
  // Serve the page under the production Content-Security-Policy.
  await page.route(url => url.pathname === '/copilot', async route => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), 'content-security-policy': CSP } });
  });
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('button', { name: /Approval policy/ })).toBeVisible();
  return problems;
}

async function say(page: Page, text: string) {
  await page.getByLabel('Message the agent').fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

// Element screenshots of tall cards would otherwise include the fixed composer.
// Set through the CSSOM: an injected <style> would itself break the CSP check.
// Hide the fixed composer and sticky header for element screenshots, so a tall card is never covered.
async function composer(page: Page, visible: boolean) {
  for (const selector of ['.cp-composer', '#cp-root > header']) {
    await page.locator(selector).evaluate((el, show) => { (el as HTMLElement).style.visibility = show ? '' : 'hidden'; }, visible);
  }
}

async function checkLayout(page: Page) {
  expect(await layoutProblems(page)).toEqual([]);
  expect(await hiddenButtons(page)).toEqual([]);
}

for (const [device, viewport] of Object.entries(VIEWPORTS)) {
  test.describe(device, () => {
    test.use({ viewport });

    test(`every card type renders cleanly (${device})`, async ({ page }) => {
      const console = await open(page);
      await checkLayout(page);
      const shots: [string, string, string][] = [
        ['What needs my attention today?', 'Open exceptions', 'attention'],
        ['Investigate FR-10501', 'Investigation FR-10501', 'investigation'],
        ['Investigate FR-10501', 'Evidence FR-10501', 'evidence'],
        ['Investigate FR-10501', 'Proposal FR-10501', 'proposal'],
        ['Investigate FR-10502', 'Investigation FR-10502', 'investigation-incomplete'],
        ['Investigate FR-10502', 'Evidence FR-10502', 'evidence-unchecked'],
        ['Handle the simple lost-parcel cases', 'Batch', 'batch'],
        ['Handle them with the policy Off', 'Batch', 'batch-off'],
        ['Handle them with the policy On', 'Batch', 'batch-on'],
        ['Why is FR-10508 different?', 'Conflict FR-10508', 'conflict'],
        ['Reply to the customers and file the carrier claim', 'Reply FR-10508', 'draft-reply'],
        ['Reply to the customers and file the carrier claim', 'Carrier claim FR-10501', 'draft-claim'],
        ['What does the policy say about lost parcels?', 'Store policy', 'policy-citation'],
        ['What can you do for me?', 'What I can do', 'capabilities'],
        ['How do agent keys work?', 'Agent keys for MCP clients', 'help-agent-keys'],
      ];
      let previous = '';
      for (const [message, region, name] of shots) {
        if (message !== previous) await say(page, message);
        previous = message;
        const card = page.getByRole('region', { name: region, exact: true }).last();
        await expect(card).toBeVisible();
        // Centre the card so the sticky header never covers its top in the screenshot.
        await card.evaluate(element => element.scrollIntoView({ block: 'center' }));
        await composer(page, false);
        await expectStableShot(page, card, `${name}-${device}.png`);
        await composer(page, true);
      }
      await say(page, 'Break something');
      const failure = page.getByRole('alert').filter({ hasText: 'Something went wrong' });
      await expect(failure.getByRole('button', { name: 'Retry' })).toBeVisible();
      await expect(failure).not.toContainText(/Traceback|Exception|stack/i);
      await composer(page, false);
      await expectStableShot(page, failure, `error-${device}.png`);
      await expectStableShot(page, page.getByRole('complementary', { name: 'Agent activity' }), `activity-${device}.png`);
      await composer(page, true);
      await checkLayout(page);
      expect(console.filter(text => /Content Security Policy|Refused to load/i.test(text))).toEqual([]);
    });

    test(`approval policy panel (${device})`, async ({ page }) => {
      await open(page);
      await page.getByRole('button', { name: /Approval policy/ }).click();
      const dialog = page.getByRole('dialog', { name: 'Approval policy' });
      await expect(dialog.getByRole('radio', { name: 'Test run (no actions)' })).toHaveAttribute('aria-checked', 'true');
      await expect(dialog.getByTestId('activation-progress')).toHaveText('Reviewed 18/50 · unsafe 0 · with 0 unsafe in 18 cases, the unsafe rate is below ~3/18 (95%)');
      await expect(dialog.getByLabel('Limit per case in euros')).toHaveValue('30');
      await expect(dialog.getByRole('button', { name: 'Save' })).toBeInViewport();
      await expectStableShot(page, dialog, `policy-panel-${device}.png`);
      expect(await layoutProblems(page, 'dialog')).toEqual([]);
      await dialog.getByRole('radio', { name: 'Automatic' }).click();
      await expect(dialog.getByText('Approves cases that meet your rules')).toBeVisible();
      await expect(dialog.getByText('Manager override reason')).toBeVisible();
    });
  });
}

test('the layout check fails on the old overlapping account menu', async ({ page }) => {
  // Reproduces the classic bug: an absolutely positioned menu item covered "Approval policy",
  // and two adjacent buttons had no spacing. Clicking by accessible name still passed there.
  await page.setContent(`<div data-layout-group style="position:relative;width:240px">
    <button style="position:absolute;top:0;left:0;width:200px">Approval policy</button>
    <button style="position:absolute;top:4px;left:0;width:200px;background:#fff">Sign out</button>
  </div>
  <div data-layout-group style="margin-top:80px;display:flex;gap:0"><button>Save</button><button>Cancel</button></div>`);
  const problems = await layoutProblems(page);
  expect(problems).toContain('overlap: "Approval policy" and "Sign out"');
  expect(problems.some(text => text.startsWith('no spacing'))).toBe(true);
  expect(await hiddenButtons(page)).toContain('Approval policy');
});
