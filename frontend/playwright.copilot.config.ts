import { defineConfig } from '@playwright/test';
import base from './playwright.config';

// Visual and layout checks with a mocked API: no backend, no paid calls.
export default defineConfig({
  ...base,
  testDir: './copilot-tests',
  outputDir: './artifacts/copilot-results',
  snapshotPathTemplate: '{testDir}/screenshots/{arg}{ext}',
  reporter: [['list']],
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.01, animations: 'disabled' } },
  webServer: { command: 'npx vite preview --host 127.0.0.1 --port 8166 --strictPort', port: 8166, reuseExistingServer: false },
  use: { ...base.use, baseURL: 'http://127.0.0.1:8166', launchOptions: { executablePath: process.env.COMMERCE_BROWSER_PATH, args: ['--no-sandbox'] } },
});
