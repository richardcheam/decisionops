import { defineConfig } from '@playwright/test';
import base from './playwright.config';

// Requires scripts/commerce_copilot_browser.py: seeded demo story, API and workers (mock specialists).
export default defineConfig({
  ...base,
  testDir: './copilot-story',
  outputDir: './artifacts/copilot-story-results',
  reporter: [['list']],
  timeout: 120_000,
  use: { ...base.use, baseURL: process.env.COMMERCE_WEB_URL || 'http://127.0.0.1:8158', launchOptions: { executablePath: process.env.COMMERCE_BROWSER_PATH, args: ['--no-sandbox'] } },
});
