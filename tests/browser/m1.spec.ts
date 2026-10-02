import { test, expect, type Page } from '../../client/node_modules/@playwright/test/index.mjs';
import { readFileSync, existsSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';

const repository = resolve(import.meta.dirname, '../..');
const operatorPath = resolve(repository, '.runtime/operator-bootstrap');
const operatorKey = process.env.STEERARCO_OPERATOR_KEY || (existsSync(operatorPath) ? readFileSync(operatorPath, 'utf8').trim() : '');
const screenshotDir = resolve(repository, 'docs/evidence/browser');
mkdirSync(screenshotDir, {recursive:true});
const vectors = JSON.parse(readFileSync(resolve(repository, 'tests/hash_vectors.json'), 'utf8'));


// Privileged test-controller inspection of the actual provider ledger. The browser,
// API and production reconciliation do not have access to this evidence source.
function providerEvidence(providerKey: string): any {
  const script = `import base64,json,os,sqlite3,sys
with sqlite3.connect(os.environ['FAKE_PROVIDER_DB']) as db:
 rows=db.execute('SELECT body,calls,request_digest FROM effects WHERE provider_key=?',(sys.argv[1],)).fetchall()
 print(json.dumps({'effect_count':str(len(rows)),'request_base64':base64.b64encode(rows[0][0]).decode() if rows else None,'calls':str(rows[0][1]) if rows else '0','request_digest':rows[0][2] if rows else None}))`;
  return JSON.parse(execFileSync(resolve(repository, 'scripts/dev-compose.sh'), ['exec', '-T', 'fake-provider', 'python', '-c', script, providerKey], {cwd:repository,encoding:'utf8'}));
}

async function get(page: Page, path: string): Promise<any> {
  return page.evaluate(async path => { const r = await fetch(`/v1${path}`, { credentials: 'same-origin' }); if (!r.ok) throw Error(`${path}: ${r.status} ${await r.text()}`); return r.json(); }, path);
}
async function login(page: Page, tenant = 'a'): Promise<void> {
  expect(operatorKey, 'A real operator bootstrap key is required; do not substitute a browser auth mock.').toBeTruthy();
  await page.goto('/');
  await page.locator('#login-tenant').selectOption(tenant);
  await page.getByLabel('Operator bootstrap key', { exact: true }).fill(operatorKey);
  await page.getByRole('button', { name: 'Sign in as human', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Human session established');
  // Empty notices are hidden by CSS and therefore absent from the accessible tree.
  await expect(page.locator('#error')).toBeEmpty();
}
async function prepare(page: Page, fault = 'accept', profile = 'qualified_fake'): Promise<any> {
  await page.locator('#task-select').selectOption('');
  await page.locator('#fault').selectOption(fault);
  await page.locator('#profile').selectOption(profile);
  await page.getByRole('button', { name: 'Create task draft', exact: true }).click();
  await expect(page.getByTestId('lifecycle')).toHaveText('DRAFT');
  await page.getByRole('button', { name: 'Confirm task scope', exact: true }).click();
  await expect(page.getByTestId('lifecycle')).toHaveText('CONFIRMED');
  await page.getByRole('button', { name: 'Prepare fixed route', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Fixed route prepared');
  const root = (await page.getByTestId('root-id').textContent())!.replace('Root ', '');
  return get(page, `/local/tasks/${root}`);
}
async function approve(page: Page): Promise<any> {
  await page.getByRole('tab', { name: 'Exact review', exact: true }).click();
  await expect(page.getByTestId('byte-verification')).toContainText('Browser verified');
  await expect(page.getByRole('button', { name: 'Approve exact message', exact: true })).toBeDisabled();
  await page.locator('#review-check').check();
  await page.getByRole('button', { name: 'Approve exact message', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Exact human approval recorded');
  const root = (await page.getByTestId('root-id').textContent())!.replace('Root ', '');
  const task = await get(page, `/local/tasks/${root}`);
  return { task, content: await get(page, `/local/reviews/${task.review_id}/content`) };
}
async function dispatchAndWait(page: Page, root: string, state: string): Promise<any> {
  await page.getByRole('tab', { name: 'Task & limits', exact: true }).click();
  await page.getByRole('button', { name: 'Dispatch approved message', exact: true }).click();
  await expect.poll(async () => (await get(page, `/local/tasks/${root}`)).operations[0]?.state, {timeout: 25_000}).toBe(state);
  await page.getByRole('button', { name: 'Refresh state', exact: true }).click();
  await expect(page.getByTestId('operation-state')).toHaveText(state);
  return get(page, `/local/tasks/${root}`);
}

test('E04 browser strict canonical profile matches Python/Node vectors, large integers and Unicode', async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => !!(window as any).steerArcoConformance);
  const results = await page.evaluate(async vectors => {
    const c = (window as any).steerArcoConformance;
    const hashes = await Promise.all(vectors.map((v:any) => c.digest(v.kind, v.input)));
    const failures: string[] = [];
    for (const raw of ['{"a":"x","a":"y"}', '{"a":"x","\\u0061":"y"}', '{"value":9007199254740993}']) { try { c.strictParse(raw); failures.push(raw); } catch {} }
    let overflow = false; try { c.parseUInt('9223372036854775808'); } catch { overflow = true; }
    return { hashes, failures, overflow, integer: c.parseUInt('9007199254740993') };
  }, vectors);
  expect(results.hashes).toEqual(vectors.map((v:any) => v.expected));
  expect(results.failures).toEqual([]);
  expect(results.overflow).toBe(true);
  expect(results.integer).toBe('9007199254740993');
});

test('M1 human confirms immutable route, reviews exact bytes and dispatches once', async ({ page }) => {
  await login(page);
  const task = await prepare(page);
  await page.getByRole('tab', { name: 'Executed route', exact: true }).click();
  const graph = await get(page, `/tasks/${task.root_id}/graph`);
  expect(JSON.parse((await page.getByTestId('executed-ir').textContent())!)).toEqual(graph);
  await expect(page.getByTestId('plan-digest')).toHaveText(task.plan_digest);
  const { content } = await approve(page);
  await expect(page.getByTestId('sender')).toHaveText(content.sender);
  await expect(page.getByTestId('to')).toHaveText(content.to.join(''));
  expect(await page.getByTestId('body').textContent()).toBe(content.body);
  expect(createHash('sha256').update(Buffer.from(content.attachment.base64, 'base64')).digest('hex')).toBe(content.attachment.sha256);
  const download = await Promise.all([page.waitForEvent('download'), page.locator('#attachment-download').click()]);
  expect(download[0].suggestedFilename()).toBe(content.attachment.filename);
  const downloadPath=await download[0].path();
  expect(readFileSync(downloadPath!).toString('base64')).toBe(content.attachment.base64);
  await page.screenshot({path:resolve(screenshotDir,'exact-review.png'),fullPage:true});
  await dispatchAndWait(page, task.root_id, 'SUCCEEDED');
  const evidence = providerEvidence(task.operations[0].provider_key);
  expect(evidence.request_base64).toBe(content.request_base64);
  expect(evidence.effect_count).toBe('1');
  test.info().annotations.push({type:'actual-provider-evidence',description:JSON.stringify({root_id:task.root_id,operation_id:task.operations[0].operation_id,reviewed_request_sha256:content.request_digest,actual_provider_request_sha256:evidence.request_digest,effect_count:evidence.effect_count,calls:evidence.calls})});
  await page.getByRole('tab', { name: 'History', exact: true }).click();
  await expect(page.getByTestId('events')).not.toContainText('No committed events');
  await expect(page.getByTestId('operations')).toContainText('SUCCEEDED');
  await expect(page.getByTestId('budgets')).toContainText('send');
});

test('M1 accepted effect with lost response shows UNKNOWN hold and qualified replay settles same operation', async ({ page }) => {
  await login(page);
  const task = await prepare(page, 'drop_response');
  const {content} = await approve(page);
  await dispatchAndWait(page, task.root_id, 'OUTCOME_UNKNOWN');
  await expect(page.getByTestId('unknown-explanation')).toContainText('logical send stays held');
  expect(providerEvidence(task.operations[0].provider_key)).toMatchObject({effect_count:'1',calls:'1',request_base64:content.request_base64});
  let state = await get(page, `/tasks/${task.root_id}`);
  expect(state.ledger.find((r:any)=>r.dimension==='send_ops')?.held).toBe('1');
  await page.getByRole('button', { name: 'Replay same operation', exact: true }).click();
  await expect.poll(async () => (await get(page, `/local/tasks/${task.root_id}`)).operations[0].state).toBe('SUCCEEDED');
  await page.getByRole('button', { name: 'Refresh state', exact: true }).click();
  await expect(page.getByTestId('operation-state')).toHaveText('SUCCEEDED');
  const after = await get(page, `/local/tasks/${task.root_id}`);
  expect(after.operations[0].operation_id).toBe(task.operations[0].operation_id);
  const evidence = providerEvidence(task.operations[0].provider_key);
  expect(evidence.effect_count).toBe('1');
  expect(evidence.calls).toBe('2');
  test.info().annotations.push({type:'actual-provider-evidence',description:JSON.stringify({root_id:task.root_id,operation_id:task.operations[0].operation_id,reviewed_request_sha256:content.request_digest,actual_provider_request_sha256:evidence.request_digest,effect_count:evidence.effect_count,calls:evidence.calls})});
  expect(evidence.request_base64).toBe(content.request_base64);
  state = await get(page, `/tasks/${task.root_id}`);
  expect(state.ledger.find((r:any)=>r.dimension==='attempt_calls')?.spent).toBe('2');
});

test('M1 snapshot overwrite and restore consumes original hold once', async ({ page }) => {
  await login(page);
  const task = await prepare(page);
  await page.getByRole('tab', { name: 'Recovery', exact: true }).click();
  await page.getByRole('button', { name: 'Prepare verified snapshot', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('PREPARED');
  await expect(page.getByTestId('proposed-content')).not.toBeEmpty();
  await page.getByRole('button', { name: 'Approve exact overwrite', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('ACTIVE');
  await page.getByRole('button', { name: 'Restore original bytes', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('RESTORED');
  const state = await get(page, `/tasks/${task.root_id}`);
  const writes = state.ledger.find((r:any)=>r.dimension==='write_ops');
  expect(writes).toMatchObject({spent:'2',held:'0'});
  await expect(page.getByRole('button', { name: 'Restore original bytes', exact: true })).toBeDisabled();
});

test('M1 newer human edit survives failed restore with protected pins and hold', async ({ page }) => {
  await login(page);
  const task = await prepare(page);
  await page.getByRole('tab', { name: 'Recovery', exact: true }).click();
  await page.getByRole('button', { name: 'Prepare verified snapshot', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('PREPARED');
  await page.getByRole('button', { name: 'Approve exact overwrite', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('ACTIVE');
  await page.getByRole('button', { name: 'Create newer human edit', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('newer human edit');
  const before = await get(page, `/local/tasks/${task.root_id}`);
  await page.getByRole('button', { name: 'Restore original bytes', exact: true }).click();
  await expect(page.getByTestId('recovery-state')).toHaveText('CONFLICT');
  await expect(page.getByTestId('conflict-explanation')).toContainText('newer human edit is preserved');
  await page.screenshot({path:resolve(screenshotDir,'recovery-conflict.png'),fullPage:true});
  const after = await get(page, `/local/tasks/${task.root_id}`);
  expect(after.documents).toEqual(before.documents);
  const state = await get(page, `/tasks/${task.root_id}`);
  expect(state.ledger.find((r:any)=>r.dimension==='write_ops')).toMatchObject({spent:'1',held:'1'});
  expect(JSON.stringify(after.recovery)).toContain('pin');
  await expect(page.getByRole('button', { name: 'Restore original bytes', exact: true })).toBeDisabled();
});

test('M1 separate tenant browser session cannot read another tenant task or review', async ({ page, browser }) => {
  await login(page, 'a');
  const task = await prepare(page);
  const other = await browser.newContext({ baseURL: process.env.STEERARCO_BROWSER_URL || 'http://127.0.0.1:8000' });
  const second = await other.newPage();
  await login(second, 'b');
  expect(await second.getByTestId('tenant-id').textContent()).not.toBe(await page.getByTestId('tenant-id').textContent());
  await expect(second.locator('#task-select')).not.toContainText(task.root_id);
  const denied = await second.evaluate(async ({ root, review }) => Promise.all([`/v1/tasks/${root}`,`/v1/local/tasks/${root}`,`/v1/reviews/${review}`,`/v1/local/reviews/${review}/content`].map(async path => (await fetch(path)).status)), { root: task.root_id, review: task.review_id });
  expect(denied.every(status => [403,404].includes(status))).toBe(true);
  await other.close();
});

test('M1 narrow viewport retains readable destinations and exact approval control', async ({ page }) => {
  await page.setViewportSize({width:390,height:844});
  await login(page);
  await prepare(page);
  await page.getByRole('tab', { name: 'Exact review', exact: true }).click();
  await expect(page.getByTestId('to')).toBeVisible();
  await expect(page.getByTestId('attachment-name')).toBeVisible();
  await expect(page.getByRole('button', {name:'Approve exact message',exact:true})).toBeVisible();
  const size = await page.evaluate(()=>({view:innerWidth,scroll:document.documentElement.scrollWidth}));
  expect(size.scroll).toBeLessThanOrEqual(size.view);
});

test('M1 agent token and missing CSRF cannot acquire human approval authority', async ({ page }) => {
  await login(page);
  const task = await prepare(page);
  const review = await get(page, `/reviews/${task.review_id}`);
  const replies = await page.evaluate(async ({review}) => {
    const envelope={schema_version:'steerarco.command/1',expected_revision:review.revision,binding_digest:review.binding_digest,challenge:review.challenge,parameters:{decision:'APPROVE'}};
    const humanWithoutCSRF=await fetch(`/v1/reviews/${review.review_id}/decide`,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify(envelope)});
    const agent=await fetch(`/v1/reviews/${review.review_id}/decide`,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer local-agent-a','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify(envelope)});
    const failedLogin=await fetch('/v1/local/login',{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer local-agent-a'},body:JSON.stringify({operator_key:'local-agent-a',tenant:'a'})});
    return {human:{status:humanWithoutCSRF.status,body:await humanWithoutCSRF.json()},agent:{status:agent.status,body:await agent.json()},failedLogin:failedLogin.status};
  },{review});
  expect(replies.human).toMatchObject({status:403,body:{code:'CSRF_REQUIRED'}});
  expect(replies.agent).toMatchObject({status:403,body:{code:'POLICY_DENIED'}});
  expect(replies.failedLogin).toBe(401);
  expect((await get(page, `/local/tasks/${task.root_id}`)).approvals).toEqual([]);
});

test('E04 material review transport mutations fail browser verification and cannot approve', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  const task = await prepare(page);
  const mutations = ['recipient', 'cc', 'bcc', 'sender', 'subject', 'body', 'attachment_filename', 'attachment_bytes', 'attachment_version', 'attachment_size', 'html', 'request_bytes', 'binding_digest', 'operation_identity', 'adapter_config', 'action_version'];
  let mutation = '';
  await page.route(`**/v1/local/reviews/${task.review_id}/content`, async route => {
    const response = await route.fetch();
    const body = await response.json();
    if(mutation==='recipient')body.to=['other@example.test'];
    if(mutation==='cc')body.cc=['other@example.test'];
    if(mutation==='bcc')body.bcc=['other@example.test'];
    if(mutation==='sender')body.sender='other-sender@example.test';
    if(mutation==='subject')body.subject+=' changed';
    if(mutation==='body')body.body+='\nUnapproved content';
    if(mutation==='attachment_filename')body.attachment.filename='unapproved.pdf';
    if(mutation==='attachment_bytes')body.attachment.base64=Buffer.from('different attachment bytes').toString('base64');
    if(mutation==='attachment_version')body.attachment.version_id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    if(mutation==='attachment_size')body.attachment.byte_length='999';
    if(mutation==='html')body.html='<p>Unapproved HTML content</p>';
    if(mutation==='request_bytes')body.request_base64=Buffer.from('{}').toString('base64');
    await route.fulfill({response,json:body});
  });
  await page.route(`**/v1/reviews/${task.review_id}`, async route => {
    const response=await route.fetch();const body=await response.json();
    if(mutation==='binding_digest')body.binding_digest='0'.repeat(64);
    if(mutation==='operation_identity')body.operation_binding.operation_id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    if(mutation==='adapter_config')body.operation_binding.adapter_config_digest='0'.repeat(64);
    if(mutation==='action_version')body.operation_binding.action.version='2';
    await route.fulfill({response,json:body});
  });
  for (mutation of mutations) {
    await test.step(mutation, async () => {
      await page.getByRole('button',{name:'Refresh state',exact:true}).click();
      await expect(page.getByRole('button',{name:'Refresh state',exact:true})).toBeEnabled();
      await page.getByRole('tab',{name:'Exact review',exact:true}).click();
      await expect(page.getByTestId('byte-verification')).toContainText('Byte verification failed');
      await expect(page.locator('#review-check')).toBeDisabled();
      await expect(page.getByRole('button',{name:'Approve exact message',exact:true})).toBeDisabled();
    });
  }
  await page.unrouteAll({behavior:'wait'});
  const durable = await get(page, `/local/tasks/${task.root_id}`);
  expect(durable.approvals).toEqual([]);
  expect(durable.attempts).toEqual([]);
  test.info().annotations.push({type:'transport-negative-cases',description:mutations.join(', ')});
});
