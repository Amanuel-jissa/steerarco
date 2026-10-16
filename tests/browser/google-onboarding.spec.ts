import { test, expect, type Page, type Locator } from '../../client/node_modules/@playwright/test/index.mjs';

// These are browser UX fixtures, not live Google qualification. Every API
// response and authorization navigation below is intercepted; no provider
// credentials, Google accounts, enrollment, or external effects are involved.
const fixtureOperator = {
  name: 'Fixture operator', token: '', kind: 'HUMAN',
  tenant_id: '00000000-0000-0000-0000-000000000101',
  principal_id: '00000000-0000-0000-0000-000000000102'
};
const fixtureSession = { identity: fixtureOperator, csrf: 'fixture-csrf-only', mode: 'live-tenant' };
const fixtureConnection = {
  connection_id: '00000000-0000-0000-0000-000000000103', service: 'gmail',
  owner_id: fixtureOperator.principal_id, revision: '7', state: 'ACTIVE',
  account: { id: 'fixture-operator@example.invalid', display_name: 'Fixture Gmail account' },
  scopes: ['https://www.googleapis.com/auth/gmail.send'], actions: ['gmail.messages.send'],
  restrictions: {
    actions: ['gmail.messages.send'],
    resources: { accounts: ['fixture-operator@example.invalid'], repositories: [], calendars: [], recipients: ['designated@example.invalid'] }
  },
  health: 'FIXTURE_ONLY', qualification: 'UNQUALIFIED', updated_at: '2026-10-05T00:00:00Z'
};
const fixtureLoginURL = 'https://google-oauth.fixture.invalid/authorize?flow=operator';
const fixtureConnectionURL = 'https://google-oauth.fixture.invalid/authorize?flow=connection';
type CapturedRequest = { method: string; path: string; payload: unknown; headers: Record<string, string> };
type FixtureOptions = { authenticated?: boolean; google?: boolean; connections?: typeof fixtureConnection[] };

async function mockOnboarding(page: Page, options: FixtureOptions = {}) {
  const google = options.google ?? true;
  let authenticated = options.authenticated ?? false;
  const requests: CapturedRequest[] = [];
  const unexpected: string[] = [];
  const services = [
    { id: 'gmail', name: 'Gmail', actions: ['gmail.messages.get', 'gmail.messages.send'], oauth_browser: google, docs: ['https://developers.google.com/gmail/api/auth/scopes'] },
    { id: 'google_calendar', name: 'Google Calendar', actions: ['google_calendar.events.list', 'google_calendar.events.create'], oauth_browser: google, docs: ['https://developers.google.com/calendar/api/auth'] },
    { id: 'github', name: 'GitHub', actions: ['github.repositories.get', 'github.issues.create'], oauth_browser: false, docs: ['https://docs.github.com/en/rest/authentication/authenticating-to-the-rest-api'] }
  ].map(service => ({ ...service, implemented: true, live_qualified: false, credential_entry: 'server_only' }));

  const applicationOrigin = new URL(String(test.info().project.use.baseURL)).origin;
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === new URL(fixtureLoginURL).origin) {
      await route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Fixture OAuth authorization</title><h1>Fixture authorization navigation only</h1>' });
    } else if (url.origin !== applicationOrigin) {
      unexpected.push(`EXTERNAL ${route.request().method()} ${url.origin}${url.pathname}`);
      await route.abort('blockedbyclient');
    } else {
      await route.fallback();
    }
  });
  await page.route('**/health', route => route.fulfill({ json: { mode: 'live-tenant', status: 'ok' } }));
  await page.route('**/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const payload = request.postData() ? request.postDataJSON() : null;
    requests.push({ method, path, payload, headers: request.headers() });
    if (method === 'GET') {
      const responses: Record<string, unknown> = {
        '/v1/auth/options': { google, mode: 'live-tenant' },
        '/v1/tasks': { tasks: [] }, '/v1/agent/packages': { packages: [] },
        '/v1/services': { services }, '/v1/connections': { connections: options.connections ?? [] },
        '/v1/agents': { agents: [] },
        // The live start page reads setup state for its checklist and proposal list.
        '/v1/policies': { policy: null, revision: '1', digest: null }, '/v1/agent/proposals': { proposals: [] }
      };
      if (path === '/v1/local/session') {
        await route.fulfill(authenticated ? { json: fixtureSession } : { status: 401, json: { code: 'UNAUTHENTICATED' } });
        return;
      }
      if (Object.hasOwn(responses, path)) {
        await route.fulfill({ json: responses[path] });
        return;
      }
    }
    if (method === 'POST' && path === '/v1/auth/google/start') {
      await route.fulfill({ json: { authorization_url: fixtureLoginURL } });
      return;
    }
    if (method === 'POST' && path === '/v1/connections/google/start') {
      await route.fulfill({ json: { authorization_url: fixtureConnectionURL } });
      return;
    }
    if (method === 'POST' && path === '/v1/auth/login') {
      authenticated = true;
      await route.fulfill({ json: fixtureSession });
      return;
    }
    unexpected.push(`${method} ${path}`);
    await route.fulfill({ status: 501, json: { code: 'UNEXPECTED_BROWSER_FIXTURE_REQUEST' } });
  });
  return {
    requests, unexpected,
    sent: (path: string) => requests.filter(request => request.path === path && request.method === 'POST')
  };
}

async function openServices(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('tenant-id')).toHaveText(fixtureOperator.tenant_id);
  await page.getByRole('tab', { name: 'Connected Services', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Connected Services', exact: true })).toBeVisible();
}

async function revealAdvanced(input: Locator) {
  const details = input.locator('xpath=ancestor::details[1]');
  await expect(details).toHaveCount(1);
  await expect(input).toBeHidden();
  await details.locator(':scope > summary').click();
  await expect(input).toBeVisible();
}

test('fixture Google operator sign-in starts a browser flow without a pasted JWT', async ({ page }) => {
  const fixture = await mockOnboarding(page);
  await page.goto('/');
  const token = page.getByLabel('Identity provider access token', { exact: true });
  await expect(token).toBeHidden();
  await expect(page.getByRole('button', { name: 'Sign in with Google', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Sign in with Google', exact: true }).click();
  await expect(page).toHaveURL(fixtureLoginURL);
  expect(fixture.sent('/v1/auth/google/start')).toHaveLength(1);
  const start = fixture.sent('/v1/auth/google/start')[0];
  expect(start.payload).toEqual({});
  expect(start.headers.authorization).toBeUndefined();
  expect(fixture.sent('/v1/auth/login')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

test('fixture live session restores tenant authority without repeating operator login', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true });
  await page.goto('/');
  await expect(page.getByTestId('tenant-id')).toHaveText(fixtureOperator.tenant_id);
  await expect(page.getByRole('button', { name: 'Refresh state', exact: true })).toBeEnabled();
  await expect(page.getByLabel('Identity provider access token', { exact: true })).toBeHidden();
  await expect(page.locator('#error')).toBeEmpty();
  expect(fixture.requests.filter(request => request.path === '/v1/local/session')).toHaveLength(1);
  expect(fixture.requests.filter(request => request.path === '/v1/tasks').length).toBeGreaterThan(0);
  expect(fixture.sent('/v1/auth/google/start')).toEqual([]);
  expect(fixture.sent('/v1/auth/login')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

test('fixture Google login callback restores the session and removes the callback marker', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true });
  await page.goto('/?google=login');
  await expect(page.getByTestId('tenant-id')).toHaveText(fixtureOperator.tenant_id);
  await expect(page).toHaveURL(new URL('/', String(test.info().project.use.baseURL)).href);
  await expect(page.getByRole('status')).toContainText('Google operator session established for this tenant.');
  await expect(page.getByRole('tab', { name: 'Task & limits', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByLabel('Identity provider access token', { exact: true })).toBeHidden();
  expect(fixture.requests.filter(request => request.method === 'POST')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

test('fixture Google connected callback restores the services view without granting task approval', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true, connections: [fixtureConnection] });
  await page.goto('/?google=connected');
  await expect(page.getByTestId('tenant-id')).toHaveText(fixtureOperator.tenant_id);
  await expect(page).toHaveURL(new URL('/', String(test.info().project.use.baseURL)).href);
  await expect(page.getByRole('tab', { name: 'Connected Services', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('heading', { name: 'Connected Services', exact: true })).toBeVisible();
  await expect(page.getByTestId('connection')).toContainText('Fixture Gmail account');
  await expect(page.getByRole('status')).toContainText('Google service connected with your chosen restrictions.');
  await expect(page.getByRole('status')).toContainText('Task confirmation and exact approval remain required.');
  expect(fixture.requests.filter(request => request.method === 'POST')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

for (const example of [
  { service: 'gmail', action: 'gmail.messages.send', resource: 'recipients', label: 'Designated recipients (one per line)', value: 'designated@example.invalid' },
  { service: 'google_calendar', action: 'google_calendar.events.create', resource: 'calendars', label: 'Designated calendars (one per line)', value: 'fixture-calendar@example.invalid' }
]) {
  test(`fixture ${example.service} connection uses designated bounded restrictions without provider credentials`, async ({ page }) => {
    const fixture = await mockOnboarding(page, { authenticated: true });
    await openServices(page);
    await page.locator('#service-kind').selectOption(example.service);
    const google = page.locator('#connection-form').getByRole('button', { name: /Google/ });
    const token = page.getByLabel('Provider access token', { exact: true });
    await expect(google).toBeVisible();
    await expect(token).toBeHidden();
    expect(await token.evaluate(input => (input as HTMLInputElement).required)).toBe(false);

    // Native designation validation and explicit action/resource checks must
    // prevent a browser authorization request for an unbounded connection.
    await page.getByLabel('I designate the entered account and resources for test execution.', { exact: true }).check();
    await google.click();
    await expect(page.locator('#error')).toContainText(/action/i);
    expect(fixture.sent('/v1/connections/google/start')).toEqual([]);
    await page.locator(`input[name="connection-actions"][value="${example.action}"]`).check();
    await google.click();
    await expect(page.locator('#error')).toContainText(new RegExp(example.resource.replace(/s$/, ''), 'i'));
    expect(fixture.sent('/v1/connections/google/start')).toEqual([]);
    await page.getByLabel(example.label, { exact: true }).fill(` ${example.value}\n${example.value} `);
    await page.getByLabel('I designate the entered account and resources for test execution.', { exact: true }).uncheck();
    await google.click();
    expect(fixture.sent('/v1/connections/google/start')).toEqual([]);
    await page.getByLabel('I designate the entered account and resources for test execution.', { exact: true }).check();
    await google.click();
    await expect(page).toHaveURL(fixtureConnectionURL);
    const start = fixture.sent('/v1/connections/google/start');
    expect(start).toHaveLength(1);
    expect(start[0].payload).toEqual({
      service: example.service, designated_test: true,
      restrictions: { actions: [example.action], resources: { accounts: [], repositories: [], calendars: [], recipients: [], [example.resource]: [example.value] } }
    });
    expect(start[0].headers['x-csrf-token']).toBe(fixtureSession.csrf);
    expect(start[0].headers.authorization).toBeUndefined();
    expect(fixture.sent('/v1/connections')).toEqual([]);
    expect(fixture.unexpected).toEqual([]);
  });
}

test('fixture Google reconnect binds the existing connection and its current revision', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true, connections: [fixtureConnection] });
  await openServices(page);
  await page.getByTestId('connection').getByRole('button', { name: 'Configure / reconnect', exact: true }).click();
  await expect(page.locator('#service-kind')).toBeDisabled();
  await page.getByLabel('I designate the entered account and resources for test execution.', { exact: true }).check();
  await page.locator('#connection-form').getByRole('button', { name: /Google/ }).click();
  await expect(page).toHaveURL(fixtureConnectionURL);
  const start = fixture.sent('/v1/connections/google/start');
  expect(start).toHaveLength(1);
  expect(start[0].payload).toEqual({
    service: 'gmail', designated_test: true, restrictions: fixtureConnection.restrictions,
    connection_id: fixtureConnection.connection_id, expected_revision: fixtureConnection.revision
  });
  expect(fixture.sent(`/v1/connections/${fixtureConnection.connection_id}/reconnect`)).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

test('fixture unavailable Google login explains configuration and keeps advanced identity login usable', async ({ page }) => {
  const fixture = await mockOnboarding(page, { google: false });
  await page.goto('/');
  const google = page.getByRole('button', { name: 'Sign in with Google', exact: true });
  if (await google.count()) await expect(google).toBeDisabled();
  await expect(page.locator('main')).toContainText(/Google.*(?:configured|unavailable|setup)|configur.*Google/i);
  const token = page.getByLabel('Identity provider access token', { exact: true });
  await revealAdvanced(token);
  await token.fill('fixture-advanced-identity-token');
  await page.getByRole('button', { name: 'Sign in as operator', exact: true }).click();
  await expect(page.getByTestId('tenant-id')).toHaveText(fixtureOperator.tenant_id);
  expect(fixture.sent('/v1/auth/login').map(request => request.payload)).toEqual([{ token: 'fixture-advanced-identity-token' }]);
  expect(fixture.sent('/v1/auth/google/start')).toEqual([]);
  await expect(page.locator('body')).not.toContainText('fixture-advanced-identity-token');
  expect(fixture.unexpected).toEqual([]);
});

test('fixture service catalog disables unconfigured Google and keeps manual credentials in advanced details', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true, google: false });
  await openServices(page);
  await page.locator('#service-kind').selectOption('gmail');
  const google = page.locator('#connection-form').getByRole('button', { name: /Google/ });
  if (await google.count()) await expect(google).toBeDisabled();
  await expect(page.locator('#panel')).toContainText(/Google.*(?:configured|unavailable|setup)|configur.*Google/i);
  await revealAdvanced(page.getByLabel('Provider access token', { exact: true }));
  await expect(page.getByRole('button', { name: 'Connect with protected credentials', exact: true })).toBeVisible();
  await page.locator('#service-kind').selectOption('github');
  await expect(page.locator('#connection-form').getByRole('button', { name: /Google/ })).toHaveCount(0);
  expect(fixture.sent('/v1/connections/google/start')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});

test('fixture agent type selects own-account login instructions independently of pairing', async ({ page }) => {
  const fixture = await mockOnboarding(page, { authenticated: true });
  await page.goto('/');
  await page.getByRole('tab', { name: 'Connected Agents', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Connected Agents', exact: true })).toBeVisible();
  const panel = page.locator('#panel');
  await page.getByLabel('Agent name', { exact: true }).fill('Fixture own-account agent');
  await expect(panel).toContainText('codex login');
  await expect(panel.locator('a[href*="openai.com"]')).toHaveCount(1);
  await page.locator('#agent-type').selectOption('claude');
  await expect(panel).toContainText('claude auth login');
  await expect(panel).not.toContainText('codex login');
  await expect(panel.locator('a[href*="claude.com"], a[href*="anthropic.com"]')).toHaveCount(1);
  await page.locator('#agent-type').selectOption('http');
  await expect(panel).toContainText(/own.*(?:client|account)|(?:client|account).*own/i);
  await expect(panel).not.toContainText('codex login');
  await expect(panel).not.toContainText('claude auth login');
  await expect(page.getByLabel('Agent name', { exact: true })).toHaveValue('Fixture own-account agent');
  expect(fixture.requests.filter(request => request.method === 'POST')).toEqual([]);
  expect(fixture.unexpected).toEqual([]);
});
