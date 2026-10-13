import { resolve } from 'node:path';
import { defineConfig } from '../../client/node_modules/@playwright/test/index.mjs';

// The from-scratch dashboard walkthrough on real PostgreSQL 18 (simulated Gmail).
// Requires STEERARCO_TEST_ADMIN_DSN for a disposable local PG18 server and a built client.
export default defineConfig({
  testDir: '.', testMatch: ['fresh-start.test.ts'], workers: 1,
  timeout: 120_000, expect: { timeout: 15_000 },
  reporter: [['list'], ['json', { outputFile: resolve(import.meta.dirname, '../../reports/fresh-start-browser.json') }]],
  outputDir: resolve(import.meta.dirname, '../../.runtime/fresh-start-browser'),
  use: { baseURL: 'http://127.0.0.1:18778', headless: true, trace: 'retain-on-failure', screenshot: 'only-on-failure',
         permissions: ['clipboard-read', 'clipboard-write'] },
  projects: [{ name: 'chromium', use: { browserName: 'chromium', launchOptions: {
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}), args: ['--no-sandbox'] } } }],
  webServer: {
    command: `${process.env.STEERARCO_TEST_PYTHON || 'python'} -B tests/browser/live_dashboard_fixture.py --port 18778`,
    cwd: resolve(import.meta.dirname, '../..'),
    url: 'http://127.0.0.1:18778/health', timeout: 60_000, reuseExistingServer: false,
    env: { PYTHONDONTWRITEBYTECODE: '1', STEERARCO_TEST_ADMIN_DSN: process.env.STEERARCO_TEST_ADMIN_DSN ?? '' }
  }
});
