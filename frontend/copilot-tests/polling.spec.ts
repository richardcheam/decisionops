import { expect, test } from '@playwright/test';
import { activity, investigation, mockApi, proposal } from './fixtures';

// Functional check, no screenshots: a case read that collides with the worker's write (HTTP 409)
// must not freeze the card at its early step. The page keeps following the run.
test('a conflict while following a running investigation does not stop the polling', async ({ page }) => {
  await mockApi(page);
  let reads = 0;
  await page.route('**/api/copilot/cases/CASE-1', async route => {
    reads += 1;
    if (reads === 2) return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'busy' }) });
    const done = reads >= 3;
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      activity: { ...activity, state: done ? 'finished' : 'running' },
      cards: done ? [investigation, proposal] : [{ ...investigation, state: 'running' }] }) });
  });
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Message the agent').fill('Investigate FR-10501');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  // The chat reply already shows a proposal, so wait on the reads: the old loop stopped at the 409 (2 reads).
  await expect.poll(() => reads, { timeout: 15_000 }).toBeGreaterThanOrEqual(3);
});

// A case view that keeps failing (for example a missing server file) must end in a visible error
// with Retry, never in a card that says "running" for ever.
test('repeated failed case reads show an error card with Retry, and Retry recovers', async ({ page }) => {
  await mockApi(page);
  let broken = true;
  let reads = 0;
  await page.route('**/api/copilot/cases/CASE-1', async route => {
    reads += 1;
    if (broken) return route.fulfill({ status: 500, contentType: 'text/plain', body: 'Internal Server Error' });
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ activity, cards: [investigation, proposal] }) });
  });
  await page.goto('/copilot');
  await page.getByLabel('Username').fill('operator');
  await page.getByLabel('Password').fill('fictional');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Message the agent').fill('Investigate FR-10501');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const alert = page.getByRole('alert').filter({ hasText: 'could not be loaded' });
  await expect(alert).toBeVisible({ timeout: 15_000 });
  await expect(alert).toContainText('Nothing changed');
  const stopped = reads;
  await page.waitForTimeout(3000);
  expect(reads).toBe(stopped); // it stopped hammering the server
  broken = false;
  await alert.getByRole('button', { name: 'Retry' }).click();
  await expect(alert).toHaveCount(0);
  expect(reads).toBeGreaterThan(stopped);
});
