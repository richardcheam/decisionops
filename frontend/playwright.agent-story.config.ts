import { defineConfig } from '@playwright/test';
import base from './playwright.config';

// Driven by scripts/commerce_agent_stories.py, which supplies APPROVAL_LINK and the fictional login.
export default defineConfig({
  ...base,
  testDir: './agent-story',
  outputDir: './artifacts/agent-story-results',
  reporter: [['list']],
  timeout: 60_000,
  use: { ...base.use, baseURL: process.env.COMMERCE_WEB_URL || 'http://127.0.0.1:8159', launchOptions: { executablePath: process.env.COMMERCE_BROWSER_PATH, args: ['--no-sandbox'] } },
});
