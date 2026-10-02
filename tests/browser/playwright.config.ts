import { resolve } from 'node:path';
import { defineConfig } from '../../client/node_modules/@playwright/test/index.mjs';

export default defineConfig({
  testDir: '.',
  testMatch: '*.spec.ts',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  workers: 1,
  fullyParallel: false,
  reporter: [['list'], ['json', { outputFile: resolve(import.meta.dirname, '../../reports/browser-results.json') }]],
  outputDir: resolve(import.meta.dirname, '../../.runtime/browser-artifacts'),
  use: {
    baseURL: process.env.STEERARCO_BROWSER_URL || 'http://127.0.0.1:8000',
    browserName: 'chromium',
    headless: true,
    launchOptions: { executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', args: ['--no-sandbox'] },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure'
  }
});
