import { test, expect, type Page, type APIRequestContext } from '../../client/node_modules/@playwright/test/index.mjs';
import { randomBytes, randomUUID } from 'node:crypto';

// docs/FRESH_START.md in a real browser: every operator step is a dashboard
// click; the "agent" calls the same HTTP API the MCP bridge uses. Real kernel
// and PostgreSQL 18; Gmail and Google's token endpoint are simulated.
const ACCOUNT = 'designated@example.test';
const INSPECT = 'http://127.0.0.1:18779/effects';

async function signIn(page: Page): Promise<void> {
  await page.goto('/');
  await page.locator('summary', { hasText: 'Advanced: identity provider token' }).click();
  await page.getByLabel('Identity provider access token', { exact: true }).fill('NONLIVE-FIXTURE-OPERATOR-TOKEN');
  await page.getByRole('button', { name: 'Sign in as operator', exact: true }).click();
  await expect(page.getByTestId('setup-checklist')).toBeVisible();
}

async function connectGmail(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'Open Connected Services', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Connected Services', exact: true })).toBeVisible();
  for (const action of ['gmail.drafts.create', 'gmail.messages.send'])
    await page.locator(`input[name="connection-actions"][value="${action}"]`).check();
  await page.getByLabel('Designated accounts (one per line)', { exact: true }).fill(ACCOUNT);
  await page.getByLabel('Designated recipients (one per line)', { exact: true }).fill(ACCOUNT);
  await page.getByLabel('I designate the entered account and resources for test execution.', { exact: true }).check();
  await page.locator('summary', { hasText: 'Advanced: connect with a provider token' }).click();
  await page.getByLabel('Provider access token', { exact: true }).fill('fixture-stored-access');
  await page.locator('summary', { hasText: 'Refresh credentials (optional)' }).click();
  await page.getByLabel('Refresh token', { exact: true }).fill('fixture-refresh-grant');
  await page.getByLabel('OAuth client ID', { exact: true }).fill('fixture-client.apps.googleusercontent.com');
  await page.getByLabel('OAuth client secret', { exact: true }).fill('fixture-client-secret');
  await page.getByRole('button', { name: 'Connect with protected credentials', exact: true }).click();
  await expect(page.getByTestId('connection')).toHaveCount(1);
  await expect(page.getByTestId('connection-revision')).toHaveText('1');
}

async function editRestrictions(page: Page): Promise<void> {
  // The reported problem: Save restrictions must visibly change the right connection.
  await page.getByTestId('connection').getByRole('button', { name: 'Configure / reconnect', exact: true }).click();
  await expect(page.getByTestId('editing-target')).toContainText(`Editing ${ACCOUNT}`);
  await expect(page.getByTestId('editing-target')).toContainText('revision 1');
  await expect(page.getByTestId('being-edited')).toBeVisible();
  await page.locator('input[name="connection-actions"][value="gmail.messages.send"]').uncheck();
  await page.getByRole('button', { name: 'Save restrictions', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('revision 1 → 2');
  await expect(page.getByTestId('connection-revision')).toHaveText('2');
  await expect(page.getByTestId('allowed-actions')).toHaveText('gmail.drafts.create');
  await expect(page.getByTestId('editing-target')).toContainText('revision 2');
  // A refused save is explained next to the button, not only at the top of the page.
  await page.locator('#connection-recipients').fill('');
  await page.getByRole('button', { name: 'Save restrictions', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('DESIGNATED_RECIPIENT_REQUIRED');
  await expect(page.locator('#error')).toContainText('DESIGNATED_RECIPIENT_REQUIRED');
  await expect(page.getByTestId('connection-revision')).toHaveText('2');
  await page.locator('#connection-recipients').fill(ACCOUNT);
  await page.locator('input[name="connection-actions"][value="gmail.messages.send"]').check();
  await page.getByRole('button', { name: 'Save restrictions', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('revision 2 → 3');
  await expect(page.getByTestId('allowed-actions')).toHaveText('gmail.drafts.create, gmail.messages.send');
  await page.getByRole('button', { name: 'Close editor', exact: true }).click();
  await expect(page.getByTestId('duplicate-warning')).toContainText(ACCOUNT);
}

async function pairAgent(page: Page, request: APIRequestContext): Promise<string> {
  await page.getByRole('tab', { name: 'Task & limits', exact: true }).click();
  await page.getByRole('button', { name: 'Open Connected Agents', exact: true }).click();
  await page.getByLabel('Agent name', { exact: true }).fill('Codex fixture');
  await page.getByRole('button', { name: 'Create pairing command', exact: true }).click();
  const command = await page.locator('#enrollment-command').inputValue();
  expect(command.startsWith("sh -c 'for p in python3.14 python3.13 python3.12 python3;")).toBeTruthy();
  const claim = command.trim().split(/\s+/).at(-1)!;
  const device_secret = randomBytes(32).toString('base64url');
  expect((await request.post('/v1/enrollment/device', { data: { claim, device_secret } })).ok()).toBeTruthy();
  await page.getByRole('button', { name: 'Inspect pairing state', exact: true }).click();
  await page.getByRole('button', { name: 'Approve this device', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('REGISTERED');
  const redeemed = await request.post('/v1/enrollment/redeem', { data: { claim, device_secret } });
  expect(redeemed.ok()).toBeTruthy();
  return (await redeemed.json()).token;
}

async function setRules(page: Page): Promise<void> {
  await page.getByRole('tab', { name: 'Scope & Rules', exact: true }).click();
  await expect(page.getByTestId('rules-quick-fill')).toBeVisible();
  await page.getByRole('button', { name: 'Fill from agent and connection', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('Filled from the agent and connection');
  await expect(page.locator('#policy-actions')).toHaveValue('gmail.drafts.create\ngmail.messages.send\ntask.observe');
  await expect(page.locator('#policy-recipients')).toHaveValue(ACCOUNT);
  await page.getByRole('button', { name: 'Save policy revision', exact: true }).click();
  await expect(page.getByTestId('panel-notice')).toContainText('Saved as revision');
}

async function agentProposes(request: APIRequestContext, token: string, action: string, subject: string): Promise<string> {
  const headers = { Authorization: `Bearer ${token}` };
  const context = await (await request.get('/v1/agent/context', { headers })).json();
  expect(context.ready).toBe(true);
  const envelope = structuredClone(context.connections[0].envelope_template);
  envelope.payload.intents = [{ action, arguments: { recipients: [ACCOUNT], subject, body: 'Hello,\n\nWritten by the agent through SteerArco.\nApproved before it reached Gmail.\n' } }];
  const proposed = await request.post('/v1/agent/proposals', { headers: { ...headers, 'Idempotency-Key': randomUUID() }, data: envelope });
  expect(proposed.ok()).toBeTruthy();
  return (await proposed.json()).proposal_id;
}

async function approveAndRun(page: Page, subject: string, run: string): Promise<void> {
  await page.getByRole('button', { name: 'Refresh state', exact: true }).click();
  const row = page.getByTestId('proposal-row').filter({ hasText: subject });
  await row.getByRole('button', { name: 'Review proposal', exact: true }).click();
  await expect(page.getByTestId('proposal-summary')).toContainText(subject);
  await page.getByRole('button', { name: 'Accept exact proposal into draft root', exact: true }).click();
  await expect(page.getByTestId('next-step')).toContainText('Confirm this task');
  await page.getByRole('button', { name: 'Confirm task scope', exact: true }).click();
  await expect(page.getByTestId('next-step')).toContainText('Prepare the exact content for review');
  await page.getByRole('button', { name: 'Prepare for review', exact: true }).click();
  await expect(page.getByTestId('next-step')).toContainText('Review and approve');
  await page.getByRole('button', { name: 'Inspect exact review', exact: true }).click();
  await expect(page.getByTestId('package-byte-verification')).toContainText('Browser verified');
  await expect(page.getByTestId('typed-review')).toContainText(subject);
  await page.locator('#package-review-check').check();
  await page.getByRole('button', { name: 'Approve exact package operations', exact: true }).click();
  await expect(page.getByTestId('next-step')).toContainText(run === 'Send email now' ? 'Send the approved email' : 'Run the approved actions');
  await page.getByRole('button', { name: run, exact: true }).click();
  await expect(page.getByTestId('next-step')).toContainText('Done');
}

test('a fresh operator connects, pairs, sets rules, then approves a Codex draft and send from the dashboard', async ({ page, request }) => {
  await signIn(page);
  await expect(page.getByTestId('setup-step')).toHaveCount(4);
  await page.getByRole('button', { name: 'Install', exact: true }).click();
  await expect(page.getByTestId('setup-step').first()).toContainText('Done');
  await connectGmail(page);
  await editRestrictions(page);
  const token = await pairAgent(page, request);
  await setRules(page);

  await page.getByRole('tab', { name: 'Task & limits', exact: true }).click();
  await expect(page.getByTestId('setup-checklist')).toContainText('Ready: ask your agent');
  await expect(page.getByTestId('draft-prompt')).toContainText(ACCOUNT);
  // The start page stays readable on a phone-width window.
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.getByRole('button', { name: 'Copy draft prompt', exact: true }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('steerarco_context');

  await agentProposes(request, token, 'gmail.drafts.create', 'Fresh start draft');
  await approveAndRun(page, 'Fresh start draft', 'Create draft now');
  let gmail = await (await request.get(INSPECT)).json();
  expect(gmail.effects).toEqual([['POST', '/gmail/v1/users/me/drafts']]);
  expect(gmail.messages[0]).toMatchObject({ to: ACCOUNT, subject: 'Fresh start draft' });

  await page.getByRole('button', { name: 'Start page', exact: true }).click();
  await agentProposes(request, token, 'gmail.messages.send', 'Fresh start send');
  await approveAndRun(page, 'Fresh start send', 'Send email now');
  gmail = await (await request.get(INSPECT)).json();
  expect(gmail.effects).toEqual([['POST', '/gmail/v1/users/me/drafts'], ['POST', '/gmail/v1/users/me/messages/send']]);
  expect(gmail.renewals).toBe(1);  // Google access renewed in memory once; no Refresh health needed.
  await expect(page.locator('#error')).toBeEmpty();
});
