import { resolve } from 'node:path';
import { defineConfig } from '../../client/node_modules/@playwright/test/index.mjs';

export default defineConfig({
  testDir: '.', testMatch: ['operator-session.test.ts', 'operator-session-review.test.ts', 'google-onboarding.spec.ts'], workers: 1,
  timeout: 30_000, expect: { timeout: 10_000 },
  reporter: [['list'], ['json', { outputFile: resolve(import.meta.dirname, '../../reports/operator-session-browser.json') }]],
  outputDir: resolve(import.meta.dirname, '../../.runtime/operator-session-browser'),
  use: { baseURL: 'http://localhost:18777', headless: true, trace: 'off' },
  projects: [
    { name: 'chromium', use: { browserName: 'chromium', launchOptions: {
      ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}),
      args: ['--no-sandbox']
    } } },
    { name: 'webkit', use: { browserName: 'webkit' } }
  ],
  webServer: {
    command: `${process.env.STEERARCO_TEST_PYTHON || 'python'} -B tests/browser/operator_session_fixture.py --port 18777`,
    cwd: resolve(import.meta.dirname, '../..'),
    url: 'http://localhost:18777/health', timeout: 30_000, reuseExistingServer: false,
    env: { PYTHONDONTWRITEBYTECODE: '1' }
  }
});
