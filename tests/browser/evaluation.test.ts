import { test,expect,type Page } from '../../client/node_modules/@playwright/test/index.mjs';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
const fixture=process.env.STEERARCO_EVALUATION_FIXTURE!;
const credentials=JSON.parse(readFileSync(resolve(fixture,'synthetic-logins.json'),'utf8'));

async function login(page:Page,user='owner') {
  await page.goto('/');const record=credentials.logins.find((x:any)=>x.username===user);
  await page.getByLabel('Username',{exact:true}).fill(user);await page.getByLabel('Password',{exact:true}).fill(record.password);
  await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('link',{name:'Setup & connections',exact:true})).toBeVisible();
}
async function tab(page:Page,name:string) {await page.getByRole('link',{name,exact:true}).click();await expect(page.getByRole('heading',{name,exact:true,level:1})).toBeVisible();}
async function refreshFixtures(page:Page) {await tab(page,'Setup & connections');await page.getByRole('button',{name:'Refresh synthetic case fixtures',exact:true}).click();await expect(page.getByRole('button',{name:'Refresh synthetic case fixtures',exact:true})).toBeEnabled();}
async function create(page:Page,caseId:string,versionName?:string) {
  await tab(page,'Job front panel');await page.getByLabel('Trusted case',{exact:true}).selectOption(caseId);
  if(versionName)await page.getByLabel('Published workflow',{exact:true}).selectOption({label:await page.getByLabel('Published workflow',{exact:true}).locator('option').filter({hasText:versionName}).innerText()});
  await page.getByRole('checkbox',{name:/I confirm this trusted case/}).check();
  await page.getByRole('button',{name:'Confirm this job',exact:true}).click();
  await expect(page.getByRole('button',{name:'Prepare exact bundle',exact:true})).toBeVisible();
  const root=await page.locator('main').getAttribute('data-job-id');
  await page.getByRole('button',{name:'Prepare exact bundle',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Run & diagram',exact:true,level:1})).toBeVisible();
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();
  await expect(page.getByRole('button',{name:'Continue workflow',exact:true})).toBeDisabled();
  return root!;
}
async function approve(page:Page) {
  await tab(page,'Exact review');await expect(page.getByRole('heading',{name:'Complete payload'}).first()).toBeVisible();
  await page.getByRole('checkbox',{name:/I reviewed the full account/}).check();await page.getByRole('button',{name:'Approve exact bundle',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Run & diagram',exact:true,level:1})).toBeVisible();
  await page.getByRole('button',{name:'Reserve selected branch',exact:true}).click();await expect(page.getByRole('button',{name:'Continue workflow',exact:true})).toBeEnabled();
}
async function processing(page:Page,state:string) {
  await page.getByLabel('Synthetic refund processing state',{exact:true}).selectOption(state);
  await page.getByRole('button',{name:'Set synthetic processing state',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Synthetic source changed');
}
async function status(page:Page) {
  await expect(page.locator('#evaluation-app')).toHaveAttribute('aria-busy','false');
  const root=await page.locator('main').getAttribute('data-job-id');
  const response=await page.request.get('/v2/evaluation/jobs/'+root);expect(response.status()).toBe(200);return (await response.json()).view;
}
async function counters(page:Page) {await expect(page.locator('#evaluation-app')).toHaveAttribute('aria-busy','false');const response=await page.request.get('/v2/evaluation/simulator');expect(response.status()).toBe(200);return (await response.json()).physical_mutations;}

test('refund-only, exact review, independent evidence, money and all eight views',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));await login(page);await refreshFixtures(page);
  const before=await counters(page);await create(page,'evaluation-01');await approve(page);
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await expect(page.getByText('Pending',{exact:true}).first()).toBeVisible();
  expect((await status(page)).financial_processing).toBe('PENDING');
  await processing(page,'ISSUED');await page.getByRole('button',{name:'Resume original observation',exact:true}).click();
  await expect(page.getByText('Satisfied',{exact:true})).toBeVisible();const view=await status(page);
  expect(view.bank_posting).toBe('UNOBSERVED');expect(view.acceptance.email).toBe('NOT_REQUIRED');
  const after=await counters(page);expect(BigInt(after.calls)-BigInt(before.calls)).toBe(1n);expect(BigInt(after.effects)-BigInt(before.effects)).toBe(1n);
  await tab(page,'History & evidence');await expect(page.getByRole('button',{name:'Download synthetic evidence'})).toBeVisible();
  await tab(page,'Recovery & incidents');await expect(page.getByRole('button',{name:'Reconcile original refund'})).toBeEnabled();
  await tab(page,'Administration');await expect(page.getByRole('heading',{name:'Financial windows & cross-window ceilings'})).toBeVisible();
  await tab(page,'Workflow library');await expect(page.getByRole('button',{name:'Open refund-only template'})).toBeVisible();
  await page.screenshot({path:resolve(process.env.STEERARCO_BROWSER_EVIDENCE!,'workflow-library.png'),fullPage:true});expect(errors).toEqual([]);
});

test('refund and exact notice, later failure remains an incident with no second send',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-02');
  await tab(page,'Exact review');await expect(page.getByRole('heading',{name:'Exact notification request'})).toBeVisible();
  await expect(page.getByText(/has been issued/).first()).toBeVisible();await approve(page);
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await processing(page,'ISSUED');
  await page.getByRole('button',{name:'Resume original observation',exact:true}).click();await expect(page.getByText('Satisfied',{exact:true})).toBeVisible();
  let after=await counters(page);expect(BigInt(after.calls)-BigInt(before.calls)).toBe(2n);
  await processing(page,'FAILED');await tab(page,'Recovery & incidents');await page.getByRole('button',{name:'Reconcile original refund',exact:true}).click();
  await expect(page.getByText('Incident',{exact:true})).toBeVisible();expect(await counters(page)).toEqual(after);
  await page.screenshot({path:resolve(process.env.STEERARCO_BROWSER_EVIDENCE!,'late-failure.png'),fullPage:true});
});

test('author edits typed structure, simulation and independent publication; customer variation executes',async({page})=>{
  await login(page,'author');await tab(page,'Workflow library');await page.getByRole('button',{name:'Open refund-only template',exact:true}).click();
  await page.getByLabel('Workflow name',{exact:true}).fill('Customer amount guard');await page.getByRole('button',{name:'Add amount guard',exact:true}).click();
  await page.getByLabel('maximum minor',{exact:true}).fill('6000');await page.getByRole('button',{name:'Save draft',exact:true}).click();
  await page.getByRole('button',{name:'Validate saved draft',exact:true}).click();await expect(page.getByText('VALIDATED',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Simulate saved draft',exact:true}).click();await expect(page.getByText(/Explanation-only simulation under/)).toBeVisible();
  await page.getByRole('button',{name:'Publish immutable version',exact:true}).click();await expect(page.getByRole('alert')).toContainText(/WORKFLOW_ROLE_REQUIRED|INDEPENDENT_PUBLISHER_REQUIRED/);
  await page.getByRole('button',{name:'Sign out',exact:true}).click();await login(page);await refreshFixtures(page);await tab(page,'Workflow library');
  await page.getByRole('button',{name:/Open draft Customer amount guard/}).click();await page.getByRole('button',{name:'Validate saved draft',exact:true}).click();
  await page.getByRole('button',{name:'Publish immutable version',exact:true}).click();await expect(page.getByRole('heading',{name:'Immutable version · Customer amount guard'})).toBeVisible();
  const before=await counters(page);await create(page,'evaluation-03','Customer amount guard');await approve(page);
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await processing(page,'ISSUED');await page.getByRole('button',{name:'Resume original observation',exact:true}).click();
  await expect(page.getByText('Satisfied',{exact:true})).toBeVisible();expect((await status(page)).selected_branch).toContain('guard:allowed');
  expect(BigInt((await counters(page)).calls)-BigInt(before.calls)).toBe(1n);
});

test('unhandled outcome is refused in the guided editor',async({page})=>{
  await login(page,'author');await tab(page,'Workflow library');await page.getByRole('button',{name:'Open refund-only template',exact:true}).click();
  await page.getByRole('button',{name:'Edit block refund',exact:true}).click();await page.getByLabel('Outcome unknown',{exact:true}).selectOption('');
  await page.getByRole('button',{name:'Save draft',exact:true}).click();await page.getByRole('button',{name:'Validate saved draft',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('MISSING_OUTCOME_HANDLER');await expect(page.getByRole('button',{name:'Publish immutable version',exact:true})).toHaveCount(0);
});

test('keyboard author layout change preserves published executable meaning',async({page})=>{
  await login(page,'author');await tab(page,'Workflow library');
  await page.getByRole('button',{name:'Inspect Customer amount guard',exact:true}).click();
  await page.getByLabel('Published block',{exact:true}).selectOption('guard');
  await page.getByLabel('Published layout x',{exact:true}).fill('75');await page.getByLabel('Published layout y',{exact:true}).fill('90');
  const before=await page.request.get('/v2/evaluation/workflows/versions');const digest=(await before.json()).items.find((v:any)=>v.name==='Customer amount guard').digest;
  const original=await (await page.request.get('/v2/evaluation/workflows/version/'+digest)).json();
  await page.getByRole('button',{name:'Save published layout',exact:true}).focus();await page.keyboard.press('Enter');
  await expect(page.getByRole('alert')).toContainText('Layout saved. Executable digest: '+digest);
  const changed=await (await page.request.get('/v2/evaluation/workflows/version/'+digest)).json();
  expect(changed.program).toEqual(original.program);expect(changed.digest).toBe(digest);expect(changed.layout.layout.guard).toEqual({x:'75',y:'90'});
});

test('concurrent job Stop refuses a stale exact approval and creates no effect',async({page,context})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);const root=await create(page,'evaluation-07');
  await tab(page,'Exact review');await page.getByRole('checkbox',{name:/I reviewed the full account/}).check();
  const second=await context.newPage();await second.goto('/');await tab(second,'Job front panel');
  await second.getByRole('row').filter({hasText:root}).getByRole('button',{name:'Open evaluation-07',exact:true}).click();await tab(second,'Recovery & incidents');
  await second.getByRole('button',{name:'Stop this job',exact:true}).click();await status(second);
  await page.getByRole('button',{name:'Approve exact bundle',exact:true}).click();await expect(page.getByRole('alert')).toContainText('VIEW_REVISION_CHANGED');
  await page.getByRole('button',{name:'Refresh job status',exact:true}).click();await expect(page.getByRole('button',{name:'Approve exact bundle',exact:true})).toBeDisabled();
  expect(await counters(page)).toEqual(before);await second.close();
});

test('tenant Stop is visible and independent owner release uses current policy',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-08');
  await tab(page,'Recovery & incidents');await page.getByRole('button',{name:'Stop tenant',exact:true}).click();
  await expect(page.locator('#evaluation-app')).toHaveAttribute('aria-busy','false');
  await tab(page,'Administration');await page.getByRole('button',{name:'Release tenant Stop',exact:true}).click();
  await expect(page.getByText('Tenant Stop is clear.',{exact:false})).toBeVisible();expect(await counters(page)).toEqual(before);
});

test('expired payment inspection is refreshed explicitly after review delay',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-09');
  await tab(page,'Exact review');const original=await status(page);const expiry=Date.parse(original.payment_observation.valid_until);
  expect(expiry-Date.now()).toBeLessThanOrEqual(30_000);
  await page.waitForTimeout(Math.max(0,expiry-Date.now()+150));
  await page.getByRole('button',{name:'Refresh job status',exact:true}).click();
  await expect(page.getByRole('button',{name:'Approve exact bundle',exact:true})).toBeDisabled();
  expect((await status(page)).payment_observation.fresh).toBe(false);expect(await counters(page)).toEqual(before);
  await page.getByRole('button',{name:'Refresh payment predicate',exact:true}).click();
  await expect(page.getByRole('button',{name:'Approve exact bundle',exact:true})).toBeEnabled();
  expect((await status(page)).bundle_digest).toBe(original.bundle_digest);
  await approve(page);await page.getByRole('button',{name:'Continue workflow',exact:true}).click();
  expect((await status(page)).financial_processing).toBe('PENDING');expect(BigInt((await counters(page)).calls)-BigInt(before.calls)).toBe(1n);
});

test('unknown notice, conservative closure and late readback keep independent axes',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-04');await approve(page);
  await page.getByLabel('Unstarted effect',{exact:true}).selectOption('notice');await page.getByLabel('Synthetic fault',{exact:true}).selectOption('lose_reply');
  await page.getByRole('button',{name:'Set fault before attempt',exact:true}).click();await expect(page.getByRole('alert')).toContainText('Fault recorded');
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await processing(page,'ISSUED');await page.getByRole('button',{name:'Resume original observation',exact:true}).click();
  await expect(page.getByText('Unknown',{exact:true}).first()).toBeVisible();await tab(page,'Recovery & incidents');
  await page.getByLabel('Audited recovery reason',{exact:true}).fill('Browser-tested synthetic conservative closure');
  await page.getByRole('button',{name:'Conservatively close unknown notice',exact:true}).click();await expect(page.getByRole('definition').filter({hasText:'Closed Uncertain'})).toBeVisible();
  await page.getByRole('button',{name:'Reconcile original notice',exact:true}).click();const view=await status(page);
  expect(view.goal).toBe('SATISFIED');expect(view.disposition).toBe('CLOSED_UNCERTAIN');expect(view.email_delivery).toBe('UNOBSERVED');
  expect(BigInt((await counters(page)).calls)-BigInt(before.calls)).toBe(2n);
  await page.screenshot({path:resolve(process.env.STEERARCO_BROWSER_EVIDENCE!,'closed-notice.png'),fullPage:true});
});

test('notification definitive failure is partial, with no reversal or additional send',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-06');await approve(page);
  await page.getByLabel('Unstarted effect',{exact:true}).selectOption('notice');await page.getByLabel('Synthetic fault',{exact:true}).selectOption('refuse');
  await page.getByRole('button',{name:'Set fault before attempt',exact:true}).click();await expect(page.getByRole('alert')).toContainText('Fault recorded');
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await processing(page,'ISSUED');await page.getByRole('button',{name:'Resume original observation',exact:true}).click();
  await expect(page.getByText('Partial',{exact:true})).toBeVisible();const view=await status(page);expect(view.financial_processing).toBe('ISSUED');
  const after=await counters(page);expect(BigInt(after.calls)-BigInt(before.calls)).toBe(2n);expect(BigInt(after.effects)-BigInt(before.effects)).toBe(1n);
});

test('unknown refund, quarantine, owner closure and Stop preserve possible liability',async({page})=>{
  await login(page);await refreshFixtures(page);const before=await counters(page);await create(page,'evaluation-05');await approve(page);
  await page.getByLabel('Readback effect',{exact:true}).selectOption('refund');await page.getByLabel('Synthetic readback availability',{exact:true}).selectOption('false');
  await page.getByRole('button',{name:'Set synthetic readback availability',exact:true}).click();await expect(page.getByRole('alert')).toContainText('availability changed');
  await page.getByRole('button',{name:'Continue workflow',exact:true}).click();await expect(page.getByText('Unknown',{exact:true}).first()).toBeVisible();
  await tab(page,'Recovery & incidents');await page.getByLabel('Audited recovery reason',{exact:true}).fill('Retain unknown liability in supervised evaluation');
  await page.getByRole('button',{name:'Conservatively close unknown refund',exact:true}).click();let view=await status(page);
  expect(view.disposition).toBe('CLOSED_UNCERTAIN');expect(view.goal).toBe('UNKNOWN');expect(view.liabilities.limits.some((l:any)=>l.liability==='5000')).toBe(true);
  await page.getByLabel('Audited recovery reason',{exact:true}).fill('Owner acknowledges retained exposure under finite ceiling');
  await page.getByRole('button',{name:'Acknowledge current quarantine',exact:true}).click();expect((await status(page)).liabilities.account.quarantined).toBe(false);
  await page.getByRole('button',{name:'Stop payment account',exact:true}).click();expect((await status(page)).liabilities.account.stopped).toBe(true);
  await tab(page,'Administration');await page.getByRole('button',{name:'Release account Stop sim-account',exact:true}).click();
  expect(BigInt((await counters(page)).calls)-BigInt(before.calls)).toBe(1n);
});
