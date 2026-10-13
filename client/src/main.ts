import './styles.css';
import { canonical, digest, semanticDigest, strictParse, parseUInt, validateRecord } from './contracts';
import { api, extensionApi, extensionCommand, command, setIdentity, setSession, type Identity, type Invoice, type LocalTask, type RunState, type Review, type ReviewContent, type CommandResult, type AuthOptions, type BrowserAuthorization } from './api';
import { ManagementPanels, type ManagementTab } from './operator-panels';
import { SetupGuide } from './setup-panel';

const app = document.querySelector<HTMLDivElement>('#app')!;
type Tab = 'front' | 'route' | 'review' | 'history' | 'recovery' | ManagementTab;
const tabs: Tab[] = ['front','route','review','history','recovery','services','agents','rules'];
const tabLabels:Record<Tab,string> = {front:'Task & limits',route:'Executed route',review:'Exact review',history:'History',recovery:'Recovery',services:'Connected Services',agents:'Connected Agents',rules:'Scope & Rules'};
const managementTab = (value:Tab): value is ManagementTab => ['services','agents','rules'].includes(value);
let identities: Identity[] = [];
let identity: Identity | undefined;
let invoices: Invoice[] = [];
let roots: {root_id: string; lifecycle?: string}[] = [];
let rootId = '';
let task: LocalTask | null = null;
let run: RunState | null = null;
let review: Review | null = null;
let content: ReviewContent | null = null;
let graph: unknown = null;
let tab: Tab = 'front';
let busy = false;
let feedback = '';
let error = '';
let lastRefreshed = '';
let verified = false;
let reviewChecked = false;
let fault = 'accept';
let profile = 'qualified_fake';
let attachmentUrl = '';
let requestUrl = '';
let mode = 'local-fixture';
let authOptions: AuthOptions = {google:false,mode:'local-fixture'};
let packageTask:Record<string,unknown> | null = null;
let packageReview:Record<string,unknown> | null = null;
let packageVerified = false;
let installedPackages:Record<string,unknown>[] = [];
let pendingProposal:Record<string,unknown> | null = null;
const management = new ManagementPanels({identity:()=>identity,busy:()=>busy,action,render,feedback:message=>{feedback=message;},root:()=>rootId,
  explain:ex=>errorText(ex instanceof Error?ex.message:String(ex),String((ex as {detail?:unknown}).detail??''))});
const setup = new SetupGuide({busy:()=>busy,human:()=>human(),action,feedback:message=>{feedback=message;},installed:()=>installedPackages,
  reloadPackages:async()=>{installedPackages=(await extensionApi<{packages:Record<string,unknown>[]}>('/agent/packages')).packages;},
  openTab:target=>{tab=target;void action(()=>management.load(target));},
  openTask:async root=>{rootId=root;packageTask=null;packageReview=null;reviewChecked=false;tab='front';await refresh();feedback='Task opened. Follow the next step shown at the top.';},
  inspectProposal:async id=>{pendingProposal=await extensionApi<Record<string,unknown>>(`/agent/proposals/${id}`);feedback='Proposal loaded. Read the exact envelope below before accepting it.';}});
const liveStart = (): boolean => mode==='live-tenant'&&!!identity&&!rootId&&tab==='front'&&!packageTask;

const e = (v: unknown): string => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
const REASONS:Record<string,string> = {
  VERSION_CHANGED:'Someone changed this item since the page loaded. Click Refresh state and try again.',
  OPERATION_HASH_MISMATCH:'The proposed content no longer matches its immutable operation. A changed message requires new exact review.',
  APPROVAL_BINDING_MISMATCH:'This approval challenge does not match the exact operation. Refresh and review again.',
  POLICY_DENIED:'Current policy or entitlement blocks this action. A finished, cancelled or expired task accepts no more work.',
  BUDGET_EXCEEDED:'The shared budget has no capacity for this action. Held capacity remains unavailable.',
  REPLAY_NOT_QUALIFIED:'This connector profile cannot safely replay an uncertain effect. The send hold remains.',
  RECOVERY_CONFLICT:'The current document head differs. The newer edit and recovery protection remain intact.',
  STALE_EVIDENCE:'The source evidence is too old. Refresh and revalidate before dispatch.',
  APPROVAL_REQUIRED:'Exact human approval (or task confirmation) is required first.',
  UNAUTHENTICATED:'Your session ended. Reload the page and sign in again.',
  CSRF_REQUIRED:'Your session changed in another tab. Reload the page and sign in again.',
  CONNECTION_VERSION_CHANGED:'The connection changed after this task was proposed (its revision differs). Ask your agent to propose the task again; it reads the new revision automatically.',
  CONNECTION_SCOPE_DENIED:'The connection does not allow this action, account or recipient. Use Configure / reconnect on the connection to allow it.',
  CONNECTION_REVOKED:'This connection is revoked or disconnected. Connect again in Connected Services.',
  PLAN_REQUIRED:'Nothing has been prepared yet. Click Prepare for review first.',
  MISSING_POLICY_AUTHORITY:'No Scope & Rules are published yet. Open Scope & Rules and use Fill from agent and connection.',
  SCOPE_RULES_DENIED:'The published Scope & Rules do not allow this.',
  POLICY_REVISION_CHANGED:'The Scope & Rules changed after this task was accepted. Ask your agent to propose it again.',
  RESOURCE_OUTSIDE_CONFIRMED_SCOPE:'A recipient, calendar or connection is outside what was designated.',
  DESIGNATED_RECIPIENT_REQUIRED:'Enter at least one designated recipient (for a test, your own address).',
  ACCOUNT_SCOPE_MISMATCH:'The designated account must be exactly the connected Google account.',
  PROVIDER_SCOPE_INSUFFICIENT:'Google did not grant the access these actions need. Reconnect and allow every requested permission.',
  UNSUPPORTED_ACTION:'Google did not grant an action you selected. Reconnect with Google and allow every requested permission.',
  CONNECTION_UNHEALTHY:'The connection is not healthy. Use Configure / reconnect.',
  COMMAND_HASH_MISMATCH:'That request was already sent with different content. Reload the page and try again.',
  PACKAGE_DIGEST_MISMATCH:'The package reference does not match the installed package.',
  UNREGISTERED_DOMAIN_PACKAGE:'Install the email and calendar package first.',
  AGENT_NOT_ACTIVE:'Choose an active paired agent.',
  CONNECTION_NOT_USABLE:'Choose an active connection with at least one allowed action.',
  INVALID_PROPOSAL_ID:'A proposal ID looks like 8-4-4-4-12 hexadecimal characters.',
  GOVERNED_PACKAGE_REQUIRED:'This task was not created from an agent proposal.',
};
const errorText = (message: string, detail = ''): string => {
  const reason = REASONS[message];
  const reasons = detail ? ` (${detail.split(',').join(', ')})` : '';
  return reason ? `${message}${reasons}: ${reason}` : message+reasons;
};
const pretty = (v: unknown): string => JSON.stringify(v, null, 2);
const quantity = (v: unknown): string => parseUInt(String(v)).toLocaleString('en-US');
const value = (v: unknown): string => typeof v === 'string' ? v : pretty(v);
const rec = (v: unknown): Record<string, unknown> => v && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, unknown> : {};
const disabled = (condition: boolean): string => condition || busy ? ' disabled' : '';
const button = (id: string, text: string, condition = false, style = ''): string => `<button type="button" id="${id}" class="${style}"${disabled(condition)}>${text}</button>`;
const human = (): boolean => identity?.kind?.toUpperCase() === 'HUMAN';
const op = () => task?.operations?.find(o=>o.slot_name==='invoice-send-primary') ?? task?.operations?.[0];
const replayQualified = (): boolean => rec(rec(op()?.manifest)._fixture_config).profile === 'qualified_fake';
const hasApproval = (): boolean => (Array.isArray(task?.approvals) ? task!.approvals : []).some(a => rec(a).decision === 'APPROVE' && rec(a).operation_id === op()?.operation_id && rec(a).binding_digest === op()?.binding_digest) || !!op()?.approval_id;

function render(): void {
  app.innerHTML = `<header><div><div class="eyebrow">SteerArco / ${mode==='live-tenant'?'Authenticated tenant':'Local governance laboratory'}</div><h1>Governed workbench</h1><p class="subtitle">Exact review. Durable execution. Protected recovery.</p></div><label>Active identity<select id="identity" aria-label="Active identity" ${mode==='live-tenant'?'disabled':''}><option value="" disabled ${!identity?'selected':''}>Sign in or choose an agent</option>${(identity && !identities.some(i=>i.principal_id===identity?.principal_id) ? [identity,...identities] : identities).map(i => `<option value="${e(i.token)}" ${identity?.token === i.token ? 'selected' : ''}>${e(i.name)} · ${e(i.kind)}</option>`).join('')}</select></label></header>
  <main>${loginPanel()}<div class="toolbar"><div><span class="badge">${mode==='live-tenant'?'LIVE MODE · TEST RESOURCES ONLY':'LOCAL FIXTURE · LIVE ADAPTERS UNQUALIFIED'}</span><p class="source-state">${identity ? `Tenant <span data-testid="tenant-id">${e(identity.tenant_id)}</span>` : 'Sign in to load authoritative state.'}</p></div><div class="actions">${button('refresh','Refresh state',!identity,'secondary')}${human()?button('sign-out','Sign out',false,'secondary'):''}<span class="source-state" data-testid="refreshed">${lastRefreshed ? `Read at ${e(lastRefreshed)}` : 'No authoritative state loaded'}</span></div></div>
  <div id="error" class="notice error" role="alert">${e(error)}</div><div id="feedback" class="notice" role="status">${e(feedback)}</div>
  <div class="toolbar"><label class="field">Your tasks<select id="task-select" aria-label="Your tasks"><option value="">${mode==='live-tenant'?'Select a confirmed task':'New invoice task'}</option>${roots.map(r => `<option value="${e(r.root_id)}" ${r.root_id === rootId ? 'selected':''}>${e(r.root_id)}${r.lifecycle ? ` · ${e(r.lifecycle)}`:''}</option>`).join('')}</select></label>${rootId ? `<span class="digest" data-testid="root-id">Root ${e(rootId)}</span>` : ''}${rootId&&mode==='live-tenant'?button('go-home','Start page',false,'secondary'):''}</div>
  <nav class="tabs" role="tablist" aria-label="Task views">${tabs.map(t=>`<button type="button" role="tab" id="tab-${t}" aria-selected="${tab===t}" aria-controls="panel">${tabLabels[t]}</button>`).join('')}</nav>
  <section id="panel" role="tabpanel" aria-labelledby="tab-${tab}">${managementTab(tab)?management.render(tab):tab==='front'?front():tab==='route'?route():tab==='review'?exactReview():tab==='history'?history():recovery()}</section>
  <footer>${mode==='live-tenant'?'Live operations require authenticated tenant authority and explicitly designated test resources.':'Local fixture identities cannot authorize live operations.'} Provider acceptance and delivery are separate facts. Irreversible email sends and issue creation cannot be undone by document restoration.</footer></main>`;
  bind();
}

function loginPanel(): string {
  if(mode==='live-tenant')return `<details class="card" ${identity?'':'open'}><summary>Operator sign-in</summary>${authOptions.google?`<p>Sign in with your Google account to open your operator session. Google service access is connected separately with your chosen restrictions.</p>${button('google-login','Sign in with Google')}`:`<p class="notice">Google sign-in needs one-time setup on the operator host. Follow <code>docs/GOOGLE_QUICKSTART.md</code> to create a fresh live configuration, register the Google OAuth application and authorize the operator account.</p><p class="hint">After preparing the fresh configuration and selecting its Compose project as described in the guide, run this from the repository directory:</p><pre>PYTHONPATH=backend .venv/bin/python scripts/google-setup.py --config-dir .local/live-google</pre><p class="hint">Complete the guide to start that server with the generated environment.</p>`}<details><summary>Advanced: identity provider token</summary><p class="hint">Use an access token from the configured trusted identity provider. The server verifies its issuer, audience, signature and tenant role. This field is for an identity provider token, never your Google password.</p><form id="live-login-form" class="actions"><label class="field">Identity provider access token<input id="identity-token" type="password" autocomplete="off" required ${busy?'disabled':''}></label><button type="submit" ${busy?'disabled':''}>Sign in as operator</button></form></details></details>`;
  return `<details class="card" ${identity ? '' : 'open'}><summary>Local operator sign-in</summary><p class="hint">Enter the bootstrap key generated by local setup. It is stored in .runtime/operator-bootstrap on the operator host. Human approval uses a separate session; agent tokens cannot create that authority.</p><form id="login-form" class="actions"><label class="field">Tenant<select id="login-tenant" ${busy?'disabled':''}><option value="a">Tenant A</option><option value="b">Tenant B</option></select></label><label class="field">Operator bootstrap key<input id="operator-key" type="password" autocomplete="off" required ${busy?'disabled':''}></label><button type="submit" ${busy?'disabled':''}>Sign in as human</button></form></details>`;
}
function front(): string {
  const invoice = invoices[0];
  if (!identity) return '<article class="card empty">Sign in to load the isolated tenant invoice and tasks.</article>';
  if(packageTask)return packageFront();
  if(mode==='live-tenant'&&!task)return `<div class="grid">${pendingProposal?proposalPanel():''}${setup.render()}<article class="card wide"><details><summary>Installed packages and opening a proposal by ID</summary><p class="hint">Connecting an account or registering an agent grants no standing task authority.</p>${packageCatalog()}${pendingProposal?'':proposalForm()}</details></article></div>`;
  if (!task) return `<div class="grid"><article class="card"><span class="label">Curated invoice</span><h2>${e(invoice?.invoice_number ?? 'Invoice')}</h2><p>${e(invoice?.client_name ?? '')}</p><p class="amount">${e(invoice?.currency ?? '')} ${invoice ? quantity(invoice.total_amount_minor) : '—'} <small>minor units</small></p><dl><dt>Exact destination</dt><dd>${e(invoice?.mailbox ?? '')}</dd><dt>Source version</dt><dd class="digest">${e(invoice?.invoice_version_id ?? '')}</dd></dl></article><article class="card"><h2>Start a structured task</h2><p>Send this exact invoice snapshot to its curated billing contact. One shared send allowance; exact message approval follows confirmation.</p><div class="stack"><label class="field">Deterministic provider behavior<select id="fault"><option value="accept" ${fault==='accept'?'selected':''}>Accept and return receipt</option><option value="drop_response" ${fault==='drop_response'?'selected':''}>Accept, then lose the response</option></select></label><label class="field">Fake connector capability<select id="profile"><option value="qualified_fake" ${profile==='qualified_fake'?'selected':''}>Qualified fake replay</option><option value="conservative_fake" ${profile==='conservative_fake'?'selected':''}>Conservative: replay blocked</option></select></label>${button('draft','Create task draft',!invoice)}</div><p class="hint">This choice is bound into the task. Fake replay evidence does not qualify a live connector.</p></article>${proposalPanel()}</div>`;
  const unknown = run?.health_flags.includes('UNCERTAIN_EFFECT') || op()?.state === 'OUTCOME_UNKNOWN';
  return `<div class="grid"><article class="card wide"><div class="status-grid"><div class="status"><span class="label">Lifecycle</span><strong data-testid="lifecycle">${e(run?.lifecycle)}</strong></div><div class="status"><span class="label">Provider acceptance</span><strong data-testid="operation-state">${e(op()?.state ?? 'Not dispatched')}</strong><small>Delivery: unobserved</small></div><div class="status"><span class="label">Recovery health</span><strong>${e(run?.health_flags.filter(f=>f!=='UNCERTAIN_EFFECT').join(', ')||'No open recovery obligation')}</strong></div></div></article>
  ${unknown?`<div class="notice warning wide" data-testid="unknown-explanation"><strong>UNKNOWN — the provider may have accepted this message.</strong><p>The logical send stays held. A timeout, cancellation or worker restart cannot prove no effect or release that capacity. Only qualified same-operation replay or verified evidence can resolve it.</p></div>`:''}
  <article class="card"><h2>Confirmed task scope</h2><dl><dt>Invoice / client</dt><dd>${e(invoice?.invoice_number)} · ${e(invoice?.client_name)}</dd><dt>Destination</dt><dd>${e(invoice?.mailbox)}</dd><dt>Contract revision</dt><dd>${e(task.revision)}</dd><dt>Mode</dt><dd>${e(rec(task.contract.freshness).mode)} · exact confirmed invoice version</dd></dl><details><summary>Inspect exact structured contract</summary><pre data-testid="contract">${e(pretty(task.contract))}</pre></details>${run?.lifecycle==='DRAFT'?`<p>Confirm this exact structured scope before a route is prepared.</p>${button('confirm','Confirm task scope',!human())}`:''}${run?.lifecycle==='CONFIRMED'&&!task.plan_digest?button('plan','Prepare fixed route'):''}${task.plan_digest?`<p class="hint">Route prepared. Inspect the immutable IR and review the exact destinations, content and attachment.</p>`:''}</article>
  <article class="card"><h2>Durable execution</h2><p class="hint">Commands are checked against current server authority, approval, version and capacity.</p><div class="actions">${button('start','Dispatch approved message',!hasApproval()||!task.plan_digest||!!op()?.state&& !['PROPOSED','RESERVED'].includes(op()!.state))}${button('cancel','Cancel forward work',!task||['QUIESCENT','STOP_REQUESTED'].includes(run?.lifecycle??''),'secondary')}${unknown?button('replay','Replay same operation',!op()||op()?.state!=='OUTCOME_UNKNOWN'||!replayQualified()):''}</div>${unknown&&!replayQualified()?'<p class="hint">The conservative fake profile blocks replay. Its send hold remains until verified outcome evidence arrives.</p>':''}<p class="hint">${!hasApproval()?'Dispatch requires exact human approval.': 'An approval is recorded; final gates still apply.'}</p><details><summary>Operation and binding</summary><pre>${e(pretty(task.operations))}</pre></details></article><article class="card wide"><h2>Authoritative budgets</h2>${budgets()}<p class="hint">Approved, spent and held counters come from PostgreSQL at sequence ${e(run?.as_of_sequence)}. Held capacity is unavailable to other branches.</p></article></div>`;
}
function budgets(): string {
  if(!run) return '<p>No durable ledger loaded.</p>';
  return `<div class="table-scroll"><table data-testid="budgets"><thead><tr><th>Scope / dimension</th><th>Approved</th><th>Spent</th><th>Held</th><th>Available</th></tr></thead><tbody>${run.ledger.map(r=>`<tr data-dimension="${e(r.dimension)}" data-scope="${e(r.scope_id)}"><td><span class="digest">${e(r.scope_id)}</span><br>${e(r.dimension)}</td><td class="number">${quantity(r.approved)}</td><td class="number">${quantity(r.spent)}</td><td class="number">${quantity(r.held)}</td><td class="number">${(parseUInt(r.approved)-parseUInt(r.spent)-parseUInt(r.held)).toLocaleString('en-US')}</td></tr>`).join('')}</tbody></table></div>`;
}
function packageCatalog():string {
  return `<div class="package-catalog">${installedPackages.length?installedPackages.map(p=>`<div class="step"><div><strong>${e(p.name??p.package_name??rec(p.manifest).name)} · v${e(p.version??p.package_version??rec(p.manifest).version)}</strong><p class="digest">${e(p.digest??p.package_digest)}</p><span class="badge">${e(p.state??p.status??'INSTALLED')}</span></div></div>`).join(''):'<p>No domain package is installed for this tenant.</p>'}</div>`;
}
function proposalForm():string {
  return `<form id="proposal-form" class="actions"><label class="field">Proposal ID<input id="proposal-id" value="${e(pendingProposal?.proposal_id??'')}" required></label><button type="submit"${disabled(!identity)}>Inspect proposal</button></form>`;
}
function proposalSummary(envelope:Record<string,unknown>):string {
  const payload=rec(envelope.payload);const intents=Array.isArray(payload.intents)?payload.intents.map(rec):[];
  if(!intents.length)return '';
  return `<div class="table-scroll"><table data-testid="proposal-summary"><thead><tr><th>Action</th><th>To / calendar</th><th>Subject / title</th><th>Body / description</th></tr></thead><tbody>${intents.map(intent=>{const args=rec(intent.arguments);return `<tr><td>${e(intent.action)}</td><td>${e(Array.isArray(args.recipients)?args.recipients.join(', '):args.calendar_id??'')}</td><td>${e(args.subject??args.title??'')}</td><td><pre class="message">${e(args.body??args.description??'')}</pre></td></tr>`;}).join('')}</tbody></table></div><p class="hint">Connection ${e(payload.connection_id)} · revision ${e(payload.connection_revision)}. Accepting creates a draft task; nothing is sent until you confirm, review and approve the exact operation.</p>`;
}
function proposalPanel():string {
  const live=mode==='live-tenant';
  const heading=live&&pendingProposal?'Review this proposal':'Inspect a connected agent proposal';
  const intro=live&&pendingProposal?'Read the exact content your agent proposed. Accept it only if it is what you want.':'Paste the proposal ID returned by the governed SDK or MCP client. Inspect its exact package, typed payload and model disclosure before binding it to a draft root.';
  return `<article class="card wide" data-testid="proposal-panel"><h2>${heading}</h2><p>${intro}</p>${live&&pendingProposal?'':proposalForm()}${pendingProposal?`${proposalSummary(rec(pendingProposal.envelope))}<dl><dt>Proposal digest / state</dt><dd class="digest">${e(pendingProposal.envelope_digest)} / ${e(pendingProposal.status??pendingProposal.state)}</dd></dl><details ${live?'':'open'}><summary>Exact envelope</summary><pre data-testid="proposed-envelope">${e(pretty(pendingProposal.envelope))}</pre></details><div class="actions">${button('accept-proposal','Accept exact proposal into draft root',!human()||pendingProposal.state==='BOUND')}${live?button('close-proposal','Close',false,'secondary'):''}</div><p class="hint">Acceptance does not confirm the task or approve its effects. Review the resulting compiled scope next.</p>`:''}</article>`;
}
const OUTCOME_REASONS:Record<string,string> = {
  PROVIDER_TOKEN_RENEWAL_FAILED:'Google refused to renew access for this connection (for example it was revoked at Google). Use Configure / reconnect on the connection, then ask your agent to propose the task again.',
  PROVIDER_HTTP_401:'Google rejected the access token. Use Configure / reconnect on the connection, then propose the task again.',
  PROVIDER_HTTP_403:'Google refused this request (missing permission or policy). Reconnect and allow every requested permission.',
  CURRENT_DISPATCH_AUTHORITY_DENIED:'The connection or rules changed after approval, so nothing was sent. Propose the task again.',
  DISPATCH_PRECONDITION_FAILED:'A current check failed before anything was sent. Propose the task again.',
};
function outcomeReason(status:Record<string,unknown>):string {
  const evidence=Array.isArray(status.evidence)?status.evidence.map(rec):[];
  const reason=evidence.map(item=>String(rec(rec(item.evidence).verified).reason??rec(item.evidence).reason??'')).find(Boolean)??'';
  return reason?`${reason}${OUTCOME_REASONS[reason]?': '+OUTCOME_REASONS[reason]:''}`:'';
}
/** One clear next step for a live package task; every button calls an existing governed route. */
function nextStep():string {
  if(mode!=='live-tenant'||!packageTask)return '';
  const status=packageTask;const lifecycle=run?.lifecycle??'';const workflow=String(status.workflow_status??status.status??'');
  const actions=(Array.isArray(status.connected_actions)?status.connected_actions:[]).map(item=>String(rec(item).action));
  const sends=actions.includes('gmail.messages.send');
  const card=(title:string,text:string,controls='',tone='')=>`<article class="card wide next-step ${tone}" data-testid="next-step"><span class="label">Next step</span><h2>${title}</h2><p>${text}</p>${controls?`<div class="actions">${controls}</div>`:''}</article>`;
  if(lifecycle==='DRAFT')return card('Confirm this task','Check the scope below, then click Confirm task scope. Confirming does not approve any email or event.');
  if(['QUIESCENT','STOP_REQUESTED'].includes(lifecycle)&&workflow!=='SUCCEEDED')return card('This task is closed','It was cancelled or reached its deadline. Ask your agent to propose a new task.');
  // Prepare/run buttons cover the connected Gmail/Calendar/issue packages.
  if(!['service_workflow','issue_triage'].includes(String(rec(status.package).name)))return '';
  if(workflow==='READY'&&!actions.length)return card('Prepare the exact content for review','SteerArco builds the exact operation from the accepted proposal and current rules. Nothing is sent. Your agent can also do this.',button('prepare-task','Prepare for review',!human()));
  if(workflow==='WAITING_REVIEW')return card('Review and approve','Click Inspect exact review below, read every recipient, subject and body line, tick the box and approve. Approval does not send anything yet.');
  if(workflow==='APPROVED'||(workflow==='READY'&&actions.length))return card(sends?'Send the approved email':'Run the approved actions',sends?'This sends the email now. A sent email cannot be unsent. Your agent can also run this step.':'This performs the approved actions now (for a draft: it appears in Gmail Drafts). Your agent can also run this step.',button('dispatch-task',sends?'Send email now':actions.every(a=>a==='gmail.drafts.create')?'Create draft now':'Run approved actions',!human(),sends?'danger':''),sends?'warning':'');
  if(workflow==='SUCCEEDED')return card('Done',sends?'Gmail accepted the email. Check the recipient inbox; delivery itself is outside SteerArco\'s view.':actions.every(a=>a==='gmail.drafts.create')?'The draft is in Gmail Drafts with exactly the approved content.':'Every approved action succeeded and was verified.','','success');
  if(workflow==='IN_FLIGHT')return card('Running','The provider call is in progress. Click Refresh state in a few seconds.',button('refresh-next','Refresh state',false,'secondary'));
  if(workflow==='FAILED_NO_EFFECT')return card('Nothing was sent',`The action stopped before reaching the provider. ${e(outcomeReason(status))}`,'','warning');
  if(['UNCERTAIN','PARTIAL_COMPLETION','PARTIAL_FAILURE'].includes(workflow))return card('Outcome needs checking','The provider may have performed an effect, so SteerArco will not retry it. Check Gmail before doing anything else, then see docs/FRESH_START.md (Troubleshooting) to settle it.','','warning');
  return '';
}
async function dispatchTask():Promise<void> {
  const name=String(rec(packageTask?.package).name??'');
  if(!name)throw Error('GOVERNED_PACKAGE_REQUIRED');
  const result=await extensionCommand<Record<string,unknown>>(`/agent/tasks/${rootId}/segments`,{schema_version:'steerarco.action_proposal/1',action:name+'.dispatch',arguments:{}});
  await refresh();
  feedback=`Run requested: ${String(result.workflow_status??result.status??'')}.`;
}
function packageFront():string {
  const status=packageTask!;
  const reference=rec(status.package);
  const effects=Array.isArray(status.connected_actions)?status.connected_actions:task?.operations??[];
  return `<div class="grid">${nextStep()}<article class="card wide"><h2>${e(reference.name)} · package v${e(reference.version)}</h2><div class="status-grid"><div class="status"><span class="label">Root lifecycle</span><strong data-testid="lifecycle">${e(run?.lifecycle)}</strong></div><div class="status"><span class="label">Execution status</span><strong data-testid="operation-state">${e(status.workflow_status??status.status)}</strong></div><div class="status"><span class="label">Current restrictions</span><strong>${e(run?.health_flags.join(', ')||'Current dispatch gates apply')}</strong></div></div><p class="digest">Package ${e(reference.digest)} · root ${e(rootId)}</p>${run?.health_flags.includes('UNCERTAIN_EFFECT')?'<div class="notice warning" data-testid="unknown-explanation">A provider may have committed an effect. Existing holds remain. Partial completion is shown per operation; no blind retries are available.</div>':''}</article>
  <article class="card"><h2>Confirmed typed scope</h2><details open><summary>Exact contract</summary><pre data-testid="contract">${e(pretty(task?.contract??status.contract))}</pre></details><details><summary>Model disclosure policy</summary><pre>${e(pretty(status.model_policy))}</pre></details>${run?.lifecycle==='DRAFT'?button('confirm','Confirm task scope',!human()):''}<p class="hint">Scope confirmation does not approve proposed effect content. Continuations retain this root and every ancestor's spent and held capacity.</p></article>
  <article class="card"><h2>Governed task actions</h2><p class="hint">Only package-registered actions accept the package's typed arguments. Agent observations and proposed plans grant no authority.</p><form id="package-action-form" class="stack"><label class="field">Registered action<select id="package-action">${(status.permitted_actions as string[]??[]).map(name=>`<option value="${e(name)}">${e(name)}</option>`).join('')}</select></label><label class="field">Typed arguments (JSON)<textarea id="package-arguments" rows="5" spellcheck="false">{}</textarea></label><button type="submit"${disabled(run?.lifecycle==='DRAFT'||!status.permitted_actions)}>Submit governed action proposal</button></form><div class="actions">${button('load-package-review','Inspect exact review',!human()||run?.lifecycle==='DRAFT'||status.workflow_status==='SUCCEEDED','secondary')}${button('cancel','Cancel forward work',!human()||['QUIESCENT','STOP_REQUESTED'].includes(run?.lifecycle??''),'secondary')}</div><p class="hint">Cancellation prevents subsequent work and preserves uncertain operations and recovery obligations.</p></article>
  <article class="card wide"><h2>Effects and trusted evidence</h2>${effects.length?`<div class="table-scroll"><table data-testid="package-effects"><thead><tr><th>Operation / action</th><th>State</th><th>Binding / evidence</th></tr></thead><tbody>${effects.map(effect=>{const item=rec(effect);return `<tr><td class="digest">${e(item.operation_id)}<br>${e(item.action??rec(item.manifest).action)}</td><td>${e(item.state??item.status)}</td><td class="digest">${e(item.binding_digest)}<br>${e(item.receipt_id??item.evidence_id??'Inspect history for trusted verification')}</td></tr>`;}).join('')}</tbody></table></div>`:'<p>No operation prepared. Planned effects are unverified until a trusted observer confirms them.</p>'}<details><summary>Durable operation details</summary><pre>${e(pretty(task?.operations??effects))}</pre></details><p class="hint">Gmail acceptance does not prove delivery. Provider creation and sends can be irreversible. There is no universal rollback or exactly-once external execution guarantee.</p></article><article class="card wide"><h2>Authoritative budgets</h2>${budgets()}</article></div>`;
}
function blockDiagram(source:unknown):string {
  const projection=rec(source);
  const plans=Array.isArray(projection.plans)?projection.plans:[projection];
  return `<div class="plan-diagram" data-testid="execution-diagram">${plans.map((raw,index)=>{const plan=rec(raw);const nodes=Array.isArray(plan.nodes)?plan.nodes:[];return `<section><h3>Plan ${index+1} · revision ${e(plan.revision)}</h3><div class="plan-nodes">${nodes.map(node=>{const item=rec(node);return `<article class="plan-node"><span class="badge">${e(item.barrier)}</span><strong>${e(rec(item.action).name)}</strong><span class="digest">Node ${e(item.node_id)}</span><span class="hint">Effect slot ${e(item.effect_slot??'none')}</span><details><summary>Typed bindings and guard</summary><pre>${e(pretty({bindings:item.bindings,guard:item.guard,inputs:item.inputs,outputs:item.outputs}))}</pre></details></article>`;}).join('')}</div>${Array.isArray(plan.edges)&&plan.edges.length?`<details><summary>Validated dependency edges</summary><pre>${e(pretty(plan.edges))}</pre></details>`:'<p class="hint">No dependency edge in this validated plan.</p>'}</section>`;}).join('')}</div>`;
}
function route(): string {
  if (!graph) return '<article class="card empty">Confirm the task and prepare its governed route to inspect the executable IR.</article>';
  return `<article class="card"><h2>Immutable route executed by the runtime</h2><p>The diagram and exact source show the same frozen server IR. Display cannot grant execution authority.</p><dl><dt>Semantic digest</dt><dd class="digest" data-testid="plan-digest">${e(task?.plan_digest??packageTask?.semantic_digest)}</dd></dl>${blockDiagram(graph)}<details open><summary>Exact validated execution representation</summary><pre data-testid="executed-ir">${e(pretty(graph))}</pre></details><p class="hint">Approval barriers, typed inputs and effect bounds are enforced by the runtime and independent validator.</p></article>`;
}
function exactReview(): string {
  if(packageTask&&rec(packageTask.package).name!=='invoice')return genericReview();
  if (!review || !content) return '<article class="card empty">Prepare the fixed route to load the exact message and its review challenge.</article>';
  return `<div class="grid"><article class="card"><h2>Exact destinations</h2><dl class="destinations"><dt>From</dt><dd data-testid="sender">${e(content.sender)}</dd><dt>To</dt><dd data-testid="to">${content.to.map(e).join('<br>')||'(empty)'}</dd><dt>CC</dt><dd data-testid="cc">${content.cc.map(e).join('<br>')||'(empty)'}</dd><dt>BCC</dt><dd data-testid="bcc">${content.bcc.map(e).join('<br>')||'(empty)'}</dd></dl><div class="separator"></div><h3 data-testid="subject">${e(content.subject)}</h3><pre class="message" data-testid="body">${e(content.body)}</pre><p class="hint">Plain-text UTF-8 is the supported M1 message format. No remote content is loaded.</p>${content.html?`<details><summary>Exact HTML source</summary><pre>${e(content.html)}</pre></details>`:''}</article>
  <article class="card"><h2>Exact attachment</h2><dl><dt>Filename</dt><dd data-testid="attachment-name">${e(content.attachment.filename)}</dd><dt>Version</dt><dd class="digest">${e(content.attachment.version_id)}</dd><dt>Size</dt><dd data-testid="attachment-size">${quantity(content.attachment.byte_length)} bytes</dd><dt>SHA-256</dt><dd class="digest" data-testid="attachment-sha">${e(content.attachment.sha256)}</dd></dl><p class="notice ${verified?'':'error'}" data-testid="byte-verification">${verified?'Browser verified the exact attachment and provider request bytes.':'Byte verification failed. Approval is blocked.'}</p><a id="attachment-download" href="${e(attachmentUrl)}" download="${e(content.attachment.filename)}">Download exact attachment bytes</a><details><summary>Preview verified PDF</summary><iframe class="preview" title="Exact invoice attachment preview" sandbox="" src="${e(attachmentUrl)}"></iframe></details></article>
  <article class="card wide"><h2>Approve this exact operation</h2><p>One irreversible send · up to ${quantity(review.approval_max_attempts)} attempts · ${quantity(review.approval_max_request_bytes)} request bytes per approved envelope.</p><p class="hint">Commit before ${e(review.commit_before)} · Retry until ${e(review.retry_until)}. Approval may still be blocked by changed source, policy or budget.</p>${review.blocking_reason_codes.length?`<p class="notice warning">Blocked: ${e(review.blocking_reason_codes.join(', '))}</p>`:''}<label class="inline-check"><input id="review-check" type="checkbox" ${reviewChecked?'checked':''}${!verified?' disabled':''}>I reviewed every destination, the full message and the exact attachment above.</label><div class="actions">${button('approve','Approve exact message',!human()||!verified||!reviewChecked||!review.eligible)}${button('deny','Deny message',!human()||!review.eligible,'secondary')}</div>${!human()?'<p class="hint">Only a human fixture reviewer can approve. Agent identities cannot acquire human approval authority.</p>':''}<details><summary>Binding, exact request and source details</summary><dl><dt>Operation binding digest</dt><dd class="digest" data-testid="binding-digest">${e(review.binding_digest)}</dd><dt>Request digest</dt><dd class="digest" data-testid="request-digest">${e(content.request_digest)}</dd></dl><a id="request-download" href="${e(requestUrl)}" download="exact-provider-request.json">Download exact serialized provider request</a><pre>${e(pretty(review.operation_binding))}</pre><pre>${e(pretty(review.message))}</pre></details></article></div>`;
}
function pendingPackageReview():boolean {
  if(!packageReview||!task)return false;
  const rows=Array.isArray(packageReview.reviews)?packageReview.reviews:[packageReview];
  // An operation already approved for its exact binding is no longer awaiting review.
  const approvals=Array.isArray(task.approvals)?task.approvals.map(rec):[];
  return rows.some(raw=>{const row=rec(raw);const obligation=task!.recovery.find(item=>item.obligation_id===row.obligation_id);const id=row.operation_id??obligation?.forward_operation_id;return task!.operations.some(operation=>operation.operation_id===id&&['PROPOSED','RESERVED'].includes(operation.state)&&!approvals.some(approval=>approval.decision==='APPROVE'&&approval.operation_id===operation.operation_id&&approval.binding_digest===operation.binding_digest));});
}
function genericReview():string {
  if(!packageReview)return `<article class="card empty">Use “Inspect exact review” after the governed agent prepares a plan. Registration and task confirmation grant no exact approval.</article>`;
  const reviews=Array.isArray(packageReview.reviews)?packageReview.reviews:[packageReview];
  const pending=pendingPackageReview();
  return `<div class="grid">${pending?'':nextStep()}<article class="card wide"><h2>Exact package operation review</h2><p>The frozen proposed arguments, resources and bindings below are the content being approved. Dispatch independently rechecks current connection/policy revisions, authority and budget.</p>${pending?'':`<p class="notice">${String(packageTask?.workflow_status)==='APPROVED'?'Approved. ':''}The immutable operation review is retained for inspection. No approval is pending.</p>`}<p class="notice ${packageVerified?'':'error'}" data-testid="package-byte-verification">${packageVerified?'Browser verified the displayed arguments and content against immutable commitments.':'Review commitment verification failed. Approval is blocked.'}</p>${reviews.map(raw=>{const item=rec(raw);return `<section class="connection-record"><h3>${e(item.action??rec(packageTask?.package).name)}</h3><dl><dt>Operation / binding</dt><dd class="digest">${e(item.operation_id??item.obligation_id)} / ${e(item.binding_digest)}</dd><dt>Connection / revision</dt><dd class="digest">${e(item.connection_id??'Internal controlled resource')} / ${e(item.connection_revision??'—')}</dd></dl><pre data-testid="typed-review">${e(typeof item.content==='string'?item.content:pretty(item.arguments??item))}</pre><details><summary>Independent validation and exact review metadata</summary><pre>${e(pretty(item))}</pre></details></section>`;}).join('')}<p class="notice warning">${e(packageReview.irreversible_effects??packageReview.recovery??'Provider creation and sends can be irreversible. Reconciliation preserves uncertain outcomes; recovery is action-specific.')}</p><label class="inline-check"><input id="package-review-check" type="checkbox" ${reviewChecked?'checked':''}${packageVerified&&pending?'':' disabled'}>I reviewed every exact action, argument, destination, resource and limitation above.</label>${button('approve-package','Approve exact package operations',!human()||!reviewChecked||!packageVerified||!pending)}<p class="hint">Changed content requires a new binding and review. Approval cannot broaden the confirmed task.</p></article></div>`;
}
async function verifyPackageReview(exact:Record<string,unknown>,task:LocalTask|null,rootId:string,graph:unknown):Promise<boolean> {
  try {
    if(exact.root_id!==rootId||!task)return false;
    if(Array.isArray(exact.reviews)) {
      if(!exact.reviews.length||exact.reviews.length>4)return false;
      for(const raw of exact.reviews) {
        const row=rec(raw),binding=rec(row.operation_binding);
        validateRecord(binding,'OperationBinding');
        const operation=task.operations.find(item=>item.operation_id===row.operation_id);
        if(!operation||operation.binding_digest!==row.binding_digest||await semanticDigest('operation-binding',binding)!==row.binding_digest)return false;
        const manifest=rec(operation.manifest),payload=rec(binding.payload);
        const canonicalArguments=canonical(row.arguments);
        const bytes=new TextEncoder().encode(canonicalArguments);
        if(canonicalArguments!==row.arguments_canonical_utf8||canonicalArguments!==canonical(manifest.arguments)||await sha256(bytes)!==row.sha256||row.sha256!==payload.sha256||String(bytes.byteLength)!==row.payload_byte_length||row.payload_byte_length!==payload.byte_length)return false;
        if(row.action!==manifest.action||row.connection_id!==manifest.connection_id||row.connection_revision!==manifest.connection_revision||binding.root_id!==rootId||binding.operation_id!==row.operation_id||await semanticDigest('connected-manifest',manifest)!==binding.manifest_digest)return false;
        const request=rec(row.provider_request);
        if(!await verifyProviderRequest(request)||canonical(request)!==canonical(manifest.provider_request))return false;
        const requestDigest=await semanticDigest('connected-request',{connection_id:row.connection_id,connection_revision:row.connection_revision,action:row.action,body_sha256:payload.sha256,provider_request_digest:await semanticDigest('provider-request',request)});
        if(requestDigest!==binding.request_digest||requestDigest!==operation.request_digest)return false;
      }
      return true;
    }
    if(typeof exact.content!=='string'||await sha256(new TextEncoder().encode(exact.content))!==exact.sha256||!graph||await semanticDigest('ir',graph)!==exact.compiled_plan_digest)return false;
    const obligation=task.recovery.find(item=>item.obligation_id===exact.obligation_id);
    return !!obligation&&obligation.target_document_id===exact.document_id&&obligation.original_version_id===exact.expected_head_version&&(!obligation.proposed_content||obligation.proposed_content===exact.content)&&(!obligation.forward_binding_digest||obligation.forward_binding_digest===exact.binding_digest);
  }catch{return false;}
}
async function verifyProviderRequest(request:Record<string,unknown>):Promise<boolean> {
  const keys=['schema_version','method','url','headers','body_base64','body_sha256','request_bytes_ceiling','request_count','read_count','app_egress_bytes_ceiling'].sort();
  if(canonical(Object.keys(request).sort())!==canonical(keys)||request.schema_version!=='steerarco.provider_request/1'||!['GET','POST','PATCH','PUT'].includes(String(request.method)))return false;
  if(typeof request.url!=='string'||request.url.length>8192||typeof request.body_base64!=='string'||request.body_base64.length>1048576||typeof request.body_sha256!=='string'||!/^[a-f0-9]{64}$/.test(request.body_sha256))return false;
  const uri=new URL(request.url);
  if(uri.protocol!=='https:'||uri.username||uri.password||uri.hash)return false;
  if(!request.headers||typeof request.headers!=='object'||Array.isArray(request.headers)||Object.keys(request.headers).length>32)return false;
  for(const [name,value] of Object.entries(request.headers))if(!/^[A-Za-z0-9-]{1,128}$/.test(name)||['authorization','proxy-authorization','cookie','set-cookie'].includes(name.toLowerCase())||typeof value!=='string'||value.length>8192||/[\r\n]/.test(value))return false;
  const body=bytes(request.body_base64);
  if(btoa(Array.from(body,char=>String.fromCharCode(char)).join(''))!==request.body_base64||await sha256(body)!==request.body_sha256)return false;
  const ceiling=parseUInt(String(request.request_bytes_ceiling)),count=parseUInt(String(request.request_count)),reads=parseUInt(String(request.read_count)),egress=parseUInt(String(request.app_egress_bytes_ceiling));
  return count>0n&&reads<=count&&ceiling>=BigInt(body.byteLength)&&egress>=ceiling;
}
function history(): string {
  if(!task) return '<article class="card empty">Create a task to inspect committed events and accounting.</article>';
  return `<div class="grid"><article class="card"><h2>Committed history</h2><p class="hint">As of sequence ${e(run?.as_of_sequence)}. Earlier uncertainty is preserved when later evidence resolves it.</p><ol class="timeline" data-testid="events">${task.events.map(event=>`<li><strong>${e(event.event_type??event.kind??event.type??'Event')}</strong><span class="hint">${e(event.sequence??event.seq??'')} · ${e(event.created_at??event.occurred_at??event.recorded_at??'')}</span><details><summary>Durable event record</summary><pre>${e(pretty(event))}</pre></details></li>`).join('')||'<li>No committed events.</li>'}</ol></article><article class="card"><h2>Operations & attempts</h2><p>Provider acceptance is separate from mail-server delivery, which remains unobserved unless verified evidence arrives.</p><pre data-testid="operations">${e(pretty(task.operations))}</pre><pre data-testid="attempts">${e(pretty(task.attempts??[]))}</pre></article><article class="card wide"><h2>Current ledger</h2>${budgets()}</article></div>`;
}
function recovery(): string {
  if(!task) return '<article class="card empty">Create and confirm a task before preparing document recovery.</article>';
  const entries = task.recovery ?? [];
  return `<div class="grid"><article class="card wide"><h2>Protected document recovery</h2><p>Snapshot preparation verifies original bytes, pins dependencies and reserves a restore write before any overwrite. Restoration compares the current head atomically and creates a new version.</p>${button('snapshot','Prepare verified snapshot',!human()||mode==='live-tenant'||run?.lifecycle==='DRAFT'||entries.length>0)}<details><summary>Current controlled document records</summary><pre data-testid="documents">${e(pretty(task.documents))}</pre></details></article>${entries.map((o,index)=>{
    const state=String(o.state??o.status??'PREPARED');
    const conflict=state==='CONFLICT';
    return `<article class="card wide" data-testid="obligation"><h3>Obligation ${e(o.obligation_id??o.id)}</h3><span class="badge" data-testid="recovery-state">${e(state)}</span>${conflict?'<div class="notice warning" data-testid="conflict-explanation"><strong>Automatic restore blocked: current head differs.</strong><p>The newer human edit is preserved. Snapshot/key pins and the restore hold remain protected.</p></div>':''}<dl><dt>Original / task-written / current heads</dt><dd class="digest">${e(o.original_version??o.original_version_id??o.original_head)} → ${e(o.expected_head??o.forward_version??o.forward_result_version_id??'not written')} → ${e(o.current_head??o.head_version_id??o.current_version_id??'see document record')}</dd></dl>${o.proposed_content?`<h3>Review exact proposed overwrite</h3><pre class="message" data-testid="proposed-content">${e(value(o.proposed_content))}</pre><p class="digest">Approval binding: ${e(o.forward_binding_digest)}</p>`:''}<div class="actions">${button(`overwrite-${index}`,'Approve exact overwrite',!human()||mode==='live-tenant'||state!=='PREPARED')}${button(`human-edit-${index}`,'Create newer human edit',!human()||mode==='live-tenant'||!['ACTIVE','RETAINED'].includes(state),'secondary')}${button(`restore-${index}`,'Restore original bytes',!human()||!['ACTIVE','RETAINED'].includes(state))}</div><p class="hint">A newer human edit is a separate fixture action. Restore never forces a changed head or borrows a second restore allowance.</p><details><summary>Snapshot, dependency pins and restore authority</summary><pre data-testid="recovery-details">${e(pretty(o))}</pre></details></article>`;
  }).join('')}</div>`;
}

function bind(): void {
  document.getElementById('login-form')?.addEventListener('submit', event=>{event.preventDefault(); const operator_key=(document.getElementById('operator-key') as HTMLInputElement).value; const tenant=(document.getElementById('login-tenant') as HTMLSelectElement).value; void action(async()=>{setIdentity('');const session=await api<{csrf:string;identity:Identity}>('/local/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operator_key,tenant})});identity=session.identity;setSession(session.csrf);rootId='';task=null;run=null;review=null;content=null;graph=null;packageTask=null;packageReview=null;management.reset();pendingProposal=null;reviewChecked=false;tab='front';await loadTenant();feedback='Human session established for the selected tenant.';});});
  document.getElementById('live-login-form')?.addEventListener('submit',event=>{event.preventDefault();const token=(document.getElementById('identity-token') as HTMLInputElement).value;void action(async()=>{setIdentity('');const session=await extensionCommand<{csrf:string;identity:Identity;mode:string}>('/auth/login',{token});identity=session.identity;setSession(session.csrf);mode=session.mode??mode;rootId='';task=null;run=null;review=null;content=null;graph=null;packageTask=null;packageReview=null;management.reset();pendingProposal=null;reviewChecked=false;tab='front';await loadTenant();feedback='Authenticated operator session established for this tenant.';});});
  const listen = (id:string, f:()=>void) => document.getElementById(id)?.addEventListener('click', f);
  listen('google-login',()=>void action(async()=>{const result=await extensionCommand<BrowserAuthorization>('/auth/google/start',{});location.assign(result.authorization_url);}));
  document.getElementById('proposal-form')?.addEventListener('submit',event=>{event.preventDefault();const proposalId=(document.getElementById('proposal-id') as HTMLInputElement).value.trim();void action(async()=>{if(!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(proposalId))throw Error('INVALID_PROPOSAL_ID');pendingProposal=await extensionApi<Record<string,unknown>>(`/agent/proposals/${proposalId}`);feedback='Immutable proposal loaded. Inspect its package and complete typed payload before acceptance.';});});
  listen('close-proposal',()=>{pendingProposal=null;render();});
  listen('prepare-task',()=>void action(async()=>{const result=await extensionCommand<Record<string,unknown>>(`/agent/tasks/${rootId}/prepare`,{});await refresh();feedback=`Prepared: ${String(result.workflow_status??result.status??'')}. Inspect the exact review next.`;}));
  listen('dispatch-task',()=>void action(dispatchTask));
  listen('refresh-next',()=>void action(refresh));
  listen('go-home',()=>{rootId='';task=null;run=null;packageTask=null;packageReview=null;reviewChecked=false;pendingProposal=null;tab='front';void action(refresh);});
  if(liveStart())setup.bind();
  listen('accept-proposal',()=>void action(async()=>{const result=await extensionCommand<Record<string,unknown>>(`/agent/proposals/${pendingProposal!.proposal_id}/accept`,{envelope_digest:pendingProposal!.envelope_digest});rootId=String(result.root_id);pendingProposal=null;packageReview=null;reviewChecked=false;await refresh();feedback='Exact proposal bound to a draft root. Confirm the compiled task scope.';}));
  document.getElementById('identity')?.addEventListener('change', async event => { identity=identities.find(i=>i.token===(event.target as HTMLSelectElement).value)!; setIdentity(identity!.token); rootId=''; task=null; run=null; review=null; content=null; graph=null;packageTask=null;packageReview=null;management.reset();pendingProposal=null; reviewChecked=false; error=''; feedback=''; tab='front'; await action(loadTenant); });
  document.getElementById('task-select')?.addEventListener('change', async event=>{rootId=(event.target as HTMLSelectElement).value;packageTask=null;packageReview=null;reviewChecked=false; await action(refresh);});
  // Returning to the live start page re-reads setup progress and proposals.
  for(const t of tabs) listen(`tab-${t}`,()=>{tab=t;if(managementTab(t))void action(()=>management.load(t));else if(liveStart())void action(refresh);else render();});
  listen('refresh',()=>void action(refresh));
  // Ends the server-side session (CSRF-bound) and clears every in-memory authority view.
  listen('sign-out',()=>void action(async()=>{await extensionCommand('/auth/logout',{});window.location.assign('/');}));
  document.getElementById('fault')?.addEventListener('change',event=>{fault=(event.target as HTMLSelectElement).value;});
  document.getElementById('profile')?.addEventListener('change',event=>{profile=(event.target as HTMLSelectElement).value;});
  document.getElementById('review-check')?.addEventListener('change',event=>{reviewChecked=(event.target as HTMLInputElement).checked; const approve=document.querySelector<HTMLButtonElement>('#approve');if(approve)approve.disabled=!human()||!verified||!reviewChecked||!review?.eligible||busy;});
  listen('draft',()=>void action(async()=>{const result=await command('/tasks/drafts',{template:'invoice.send_current',request_text:'Send this exact invoice snapshot to its curated billing contact.',slots:{fault,profile}},'0');rootId=result.entity_id;await refresh();feedback='Draft created. Confirm the exact task scope.';}));
  listen('confirm',()=>void perform(()=>command(`${packageTask?'/agent':''}/tasks/${rootId}/confirm`,{draft_digest:task!.draft_digest},task!.revision,task!.draft_digest,task!.confirmation_challenge),'Task scope confirmed.'));
  listen('plan',()=>void perform(()=>command(`/tasks/${rootId}/plans`,{contract_revision:task!.revision,route_preference:'TEMPLATE'},task!.revision),'Fixed route prepared. Review its exact bytes.'));
  listen('approve',()=>void perform(()=>command(`/reviews/${review!.review_id}/decide`,{decision:'APPROVE'},review!.revision,review!.binding_digest,review!.challenge),'Exact human approval recorded. Final dispatch gates still apply.'));
  listen('deny',()=>void perform(()=>command(`/reviews/${review!.review_id}/decide`,{decision:'DENY'},review!.revision,review!.binding_digest,review!.challenge),'Message denied.'));
  listen('start',()=>void perform(()=>command(`/tasks/${rootId}/start`,{plan_digest:task!.plan_digest},task!.revision),'Dispatch command recorded. Refresh to read the worker outcome.'));
  listen('cancel',()=>void perform(()=>command(`/tasks/${rootId}/cancel`,{recovery_choice:'CONTINUE_VALID_RESTORE',reason:'Human cancelled forward work'},task!.revision),'Cancellation recorded; uncertain effects and recovery remain visible.'));
  document.getElementById('package-action-form')?.addEventListener('submit',event=>{event.preventDefault();const actionName=(document.getElementById('package-action') as HTMLSelectElement).value;const raw=(document.getElementById('package-arguments') as HTMLTextAreaElement).value;void action(async()=>{const argumentsValue=strictParse(raw);if(!argumentsValue||typeof argumentsValue!=='object'||Array.isArray(argumentsValue))throw Error('INVALID_TYPED_ARGUMENTS');await extensionCommand(`/agent/tasks/${rootId}/segments`,{schema_version:'steerarco.action_proposal/1',action:actionName,arguments:argumentsValue});await refresh();feedback='Governed action proposal processed. Inspect its durable status and exact review.';});});
  listen('load-package-review',()=>void action(async()=>{
    // External agents prepare operations independently of this browser snapshot.
    // Invalidate prior consent before refreshing; failed reads must stay blocked.
    packageReview=null;packageVerified=false;reviewChecked=false;
    await refresh();
    packageReview=await extensionApi<Record<string,unknown>>(`/agent/tasks/${rootId}/review`);
    packageVerified=await verifyPackageReview(packageReview,task,rootId,graph);
    tab='review';feedback='Exact package review loaded. Inspect every action and argument.';
  }));
  document.getElementById('package-review-check')?.addEventListener('change',event=>{reviewChecked=(event.target as HTMLInputElement).checked;const approve=document.querySelector<HTMLButtonElement>('#approve-package');if(approve)approve.disabled=!human()||!reviewChecked||!packageVerified||!pendingPackageReview()||busy;});
  listen('approve-package',()=>void action(async()=>{if(!packageVerified||!reviewChecked||!human()||!pendingPackageReview())throw Error('REVIEW_COMMITMENT_REQUIRED');const exact=packageReview!;const parameters=Array.isArray(exact.reviews)?{reviews:exact.reviews.map(raw=>{const row=rec(raw);return {operation_id:row.operation_id,binding_digest:row.binding_digest,challenge:row.challenge};})}:{binding_digest:exact.binding_digest,challenge:exact.challenge,plan_digest:exact.plan_digest};await extensionCommand(`/agent/tasks/${rootId}/approve`,parameters);await refresh();feedback='Exact package operations approved. Current dispatch gates still apply.';}));
  listen('replay',()=>void perform(()=>command(`/local/operations/${op()!.operation_id}/replay`,{},task!.revision),'Same-operation replay requested.'));
  listen('snapshot',()=>void perform(()=>command(`/local/tasks/${rootId}/snapshot`,{},task!.revision),'Verified snapshot and restore capacity prepared.'));
  task?.recovery?.forEach((o,index)=>{
    const id=String(o.obligation_id??o.id);
    listen(`overwrite-${index}`,()=>void perform(()=>command(`/local/obligations/${id}/overwrite`,{approval_digest:o.forward_binding_digest},task!.revision),'Exact overwrite committed; original snapshot remains protected.'));
    listen(`human-edit-${index}`,()=>void perform(()=>command(`/local/documents/${o.document_id??o.target_document_id}/human-edit`,{},task!.revision),'A newer human edit is now the current head.'));
    listen(`restore-${index}`,()=>void perform(()=>command(`/obligations/${id}/restore`,{expected_head:o.expected_head??o.forward_version??o.forward_result_version_id},String(o.revision??task!.revision)),'Restore command completed. Inspect the authoritative recovery state.'));
  });
  if(managementTab(tab))management.bind(tab);
}
async function action(fn:()=>Promise<void>): Promise<void> {
  if(busy)return;
  busy=true;error='';feedback='';render();
  try{await fn();}catch(ex){error=errorText(ex instanceof Error?ex.message:String(ex),String((ex as {detail?:unknown}).detail??''));}finally{busy=false;render();}
  // Errors appear at the top of the page; never leave one out of view.
  if(error)document.getElementById('error')?.scrollIntoView({block:'nearest'});
}
async function perform(fn:()=>Promise<CommandResult>,message:string):Promise<void>{
  await action(async()=>{try{const result=await fn();feedback=result.reason_code?`${result.status}: ${result.reason_code}`:message;}finally{await refresh();}});
}
async function loadTenant():Promise<void>{
  const [catalog,list,packages]=await Promise.all([mode==='live-tenant'?Promise.resolve({invoices:[]}):api<{invoices:Invoice[]}>('/local/catalog'),api<{tasks:{root_id:string;lifecycle?:string}[]}>('/tasks'),extensionApi<{packages:Record<string,unknown>[]}>('/agent/packages')]);
  invoices=catalog.invoices;roots=list.tasks;installedPackages=packages.packages;setup.reset();await refresh();
}
async function refresh():Promise<void>{
  if(!identity)return;
  if(managementTab(tab))await management.load(tab);
  const list=await api<{tasks:{root_id:string;lifecycle?:string}[]}>('/tasks');roots=list.tasks;
  if(!rootId){
    task=null;run=null;review=null;content=null;graph=null;packageTask=null;packageReview=null;
    if(mode==='live-tenant'&&human()){installedPackages=(await extensionApi<{packages:Record<string,unknown>[]}>('/agent/packages')).packages;await setup.load();}
    lastRefreshed=new Date().toLocaleTimeString();return;
  }
  try{packageTask=await extensionApi<Record<string,unknown>>(`/agent/tasks/${rootId}`);}catch(ex){if(ex instanceof Error&&ex.message==='NOT_FOUND')packageTask=null;else throw ex;}
  run=await api<RunState>(`/tasks/${rootId}`);
  if(mode==='live-tenant'){
    if(!packageTask)throw Error('GOVERNED_PACKAGE_REQUIRED');
    const status=packageTask;
    task={...status,root_id:rootId,revision:String(status.revision??rec(status.contract).revision??'1'),contract:rec(status.contract),draft_digest:String(status.contract_digest??''),confirmation_challenge:String(status.confirmation_challenge??''),operations:Array.isArray(status.operations)?status.operations as LocalTask['operations']:[],budgets:status.ledger,events:Array.isArray(status.events)?status.events as Record<string,unknown>[]:[],recovery:Array.isArray(status.recovery)?status.recovery as Record<string,unknown>[]:[],documents:Array.isArray(status.documents)?status.documents as Record<string,unknown>[]:[]};
  }else task=await api<LocalTask>(`/local/tasks/${rootId}`);
  if(packageTask){try{graph=await extensionApi<unknown>(`/agent/tasks/${rootId}/graph`);const projection=rec(graph);for(const plan of Array.isArray(projection.plans)?projection.plans:[graph])validateRecord(plan,'IR');}catch(ex){if(ex instanceof Error&&['PLAN_REQUIRED','NOT_FOUND'].includes(ex.message))graph=null;else throw ex;}}else graph=task.plan_digest?await api<unknown>(`/tasks/${rootId}/graph`):null;
  if(packageReview){const previous=pretty(packageReview);if(pendingPackageReview())packageReview=await extensionApi<Record<string,unknown>>(`/agent/tasks/${rootId}/review`);packageVerified=await verifyPackageReview(packageReview,task,rootId,graph);if(previous!==pretty(packageReview)||!pendingPackageReview())reviewChecked=false;}
  if(task.review_id){
    const previousBinding=review ? [review.binding_digest,review.revision,review.challenge,content?.request_digest].join(':') : '';
    review=null;content=null;verified=false;
    [review,content]=await Promise.all([api<Review>(`/reviews/${task.review_id}`),api<ReviewContent>(`/local/reviews/${task.review_id}/content`)]);
    if(previousBinding!==[review.binding_digest,review.revision,review.challenge,content.request_digest].join(':'))reviewChecked=false;
    verified=await verifyContent(content,review);
    if(attachmentUrl)URL.revokeObjectURL(attachmentUrl);if(requestUrl)URL.revokeObjectURL(requestUrl);
    attachmentUrl=URL.createObjectURL(new Blob([bytes(content.attachment.base64)],{type:'application/pdf'}));
    requestUrl=URL.createObjectURL(new Blob([bytes(content.request_base64)],{type:'application/json'}));
  }else{review=null;content=null;verified=false;}
  lastRefreshed=new Date().toLocaleTimeString();
}
export function bytes(base64:string):Uint8Array<ArrayBuffer>{return Uint8Array.from(atob(base64),c=>c.charCodeAt(0));}
export async function sha256(data:Uint8Array<ArrayBuffer>):Promise<string>{return [...new Uint8Array(await crypto.subtle.digest('SHA-256',data))].map(b=>b.toString(16).padStart(2,'0')).join('');}
async function verifyContent(c:ReviewContent,r:Review):Promise<boolean>{
  try{
    if(c.html!=null)return false;
    const attachment=bytes(c.attachment.base64);const request=bytes(c.request_base64);
    const serialized=rec(strictParse(new TextDecoder('utf-8',{fatal:true}).decode(request)));
    const serializedAttachment=rec((serialized.attachments as unknown[])[0]);
    const message=r.message;
    const requestMatches=serialized.from===c.sender && canonical(serialized.to)===canonical(c.to) && canonical(serialized.cc)===canonical(c.cc) && canonical(serialized.bcc)===canonical(c.bcc) && serialized.subject===c.subject && serialized.text===c.body && serializedAttachment.filename===c.attachment.filename && serializedAttachment.content===c.attachment.base64;
    const manifestMatches=message.sender_mailbox===c.sender && canonical(message.to)===canonical(c.to) && canonical(message.cc)===canonical(c.cc) && canonical(message.bcc)===canonical(c.bcc) && await sha256(new TextEncoder().encode(c.subject))===rec(message.subject).sha256 && await sha256(new TextEncoder().encode(c.body))===rec(message.body).sha256;
    const manifestAttachment=rec((r.message.attachments as unknown[])[0]);const artifact=rec(manifestAttachment.artifact);const reference=rec(artifact.bytes);
    return requestMatches && manifestMatches && await semanticDigest('operation-binding',r.operation_binding)===r.binding_digest && await semanticDigest('message',r.message)===r.operation_binding.manifest_digest && r.operation_binding.payload.sha256===c.request_digest && r.operation_binding.payload.byte_length===String(request.byteLength) && await sha256(attachment)===c.attachment.sha256 && String(attachment.byteLength)===c.attachment.byte_length && await sha256(request)===c.request_digest && reference.sha256===c.attachment.sha256 && reference.byte_length===c.attachment.byte_length && manifestAttachment.filename===c.attachment.filename && artifact.version_id===c.attachment.version_id;
  }catch{return false;}
}
// The test surface exercises the same functions used by the visible application;
// it exposes no credentials, mutation helpers or privileged authority.
Object.assign(window,{steerArcoConformance:{canonical,digest,strictParse,parseUInt:(v:string)=>parseUInt(v).toString(),sha256,verifyPackageReview}});
async function boot():Promise<void>{
  busy=true;render();
  const callback=new URL(location.href);
  const googleResult=callback.searchParams.get('google');
  if(googleResult==='login'||googleResult==='connected'){callback.searchParams.delete('google');window.history.replaceState(null,'',callback.pathname+callback.search+callback.hash);}
  try{
    const response=await fetch('/health',{cache:'no-store'});if(!response.ok)throw Error('API_UNAVAILABLE');mode=String(rec(strictParse(await response.text())).mode??'local-fixture');
    authOptions=await extensionApi<AuthOptions>('/auth/options');mode=authOptions.mode??mode;
    if(mode!=='live-tenant'){const response=await api<{identities:Identity[]}>('/local/identities');identities=response.identities;}
    try{
      const session=await extensionApi<{csrf:string;identity:Identity;mode?:string}>('/local/session');identity=session.identity;setSession(session.csrf);mode=session.mode??mode;
      if(googleResult==='connected')tab='services';
      await loadTenant();
      if(googleResult==='login')feedback='Google operator session established for this tenant. Connect services and pair your agent to continue.';
      if(googleResult==='connected')feedback='Google service connected with your chosen restrictions. Task confirmation and exact approval remain required.';
    }catch(ex){identity=undefined;if(!(ex instanceof Error&&ex.message==='UNAUTHENTICATED'))throw ex;if(googleResult==='login'||googleResult==='connected')throw Error('The operator session could not be restored after Google returned. Open the configured server address and start a fresh sign-in.');}
  }catch(ex){error=errorText(ex instanceof Error?ex.message:String(ex));}
  busy=false;render();
}
void boot();
