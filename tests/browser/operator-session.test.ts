import { test, expect } from '../../client/node_modules/@playwright/test/index.mjs';

// Real HTTP handler/cookie storage/UI, synthetic Google page and identity
// transport. No real Google account, provider credentials or live effects.
test('operator callback establishes a browser session and preserves approval boundaries', async ({ page, context, baseURL }) => {
  await page.route('https://accounts.google.com/**', async route => {
    const auth = new URL(route.request().url());
    const callback = new URL(auth.searchParams.get('redirect_uri')!);
    callback.searchParams.set('state', auth.searchParams.get('state')!);
    callback.searchParams.set('code', 'NONLIVE-BROWSER-CODE');
    await route.fulfill({ contentType: 'text/html', body: `<h1>NONLIVE Google consent fixture</h1><a href="${callback.href.replace(/&/g, '&amp;')}">Return to operator</a>` });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Sign in with Google', exact: true }).click();
  await page.getByRole('link', { name: 'Return to operator', exact: true }).click();
  await expect(page.getByTestId('tenant-id')).toHaveText('designated-tenant');
  await expect(page.getByRole('status')).toContainText('Google operator session established');
  await expect(page.locator('#error')).toBeEmpty();
  const cookies = await context.cookies(baseURL!);
  const session = cookies.find(cookie => cookie.name === 'steerarco_session')!;
  expect(session).toBeDefined();
  expect(session.httpOnly).toBe(true);
  expect(session.secure).toBe(false);
  expect(session.sameSite).toBe('Strict');
  expect(await page.evaluate(() => document.cookie)).not.toContain('steerarco_session');
  const csrfBlock = await page.evaluate(async () => {
    const response = await fetch('/v1/connections/google/start', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    });
    return { status: response.status, result: await response.json() };
  });
  expect(csrfBlock.status).toBe(403);
  expect(csrfBlock.result.code).toBe('CSRF_REQUIRED');
  await page.reload();
  await expect(page.getByTestId('tenant-id')).toHaveText('designated-tenant');
  await expect(page.locator('#error')).toBeEmpty();
  // Losing the cookie produces an explicit error, without creating authority.
  await context.clearCookies();
  await page.goto('/?google=login');
  await expect(page.locator('#error')).toContainText('operator session could not be restored');
  await expect(page.getByTestId('tenant-id')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Sign in with Google', exact: true })).toBeEnabled();
});
