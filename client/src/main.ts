import './styles.css';
import { canonical, digest, semanticDigest, strictParse, parseUInt } from './contracts';
import { api, command, setIdentity, setSession, type Identity, type Invoice, type LocalTask, type RunState, type Review, type ReviewContent, type CommandResult } from './api';

const app = document.querySelector<HTMLDivElement>('#app')!;
type Tab = 'front' | 'route' | 'review' | 'history' | 'recovery';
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

const e = (v: unknown): string => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
const errorText = (message: string): string => { const reasons:Record<string,string> = {VERSION_CHANGED:'The reviewed source or command revision changed. Refresh the task and review its current version.',OPERATION_HASH_MISMATCH:'The proposed content no longer matches its immutable operation. A changed message requires new exact review.',APPROVAL_BINDING_MISMATCH:'This approval challenge does not match the exact operation.',POLICY_DENIED:'Current policy or entitlement blocks this action.',BUDGET_EXCEEDED:'The shared budget has no capacity for this action. Held capacity remains unavailable.',REPLAY_NOT_QUALIFIED:'This connector profile cannot safely replay an uncertain effect. The send hold remains.',RECOVERY_CONFLICT:'The current document head differs. The newer edit and recovery protection remain intact.',STALE_EVIDENCE:'The source evidence is too old. Refresh and revalidate before dispatch.',APPROVAL_REQUIRED:'Exact human approval is required before dispatch.'}; return reasons[message] ? `${message}: ${reasons[message]}` : message; };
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
  app.innerHTML = `<header><div><div class="eyebrow">SteerArco / M1 local laboratory</div><h1>Invoice workbench</h1><p class="subtitle">Exact review. Durable execution. Protected recovery.</p></div><label>Active identity<select id="identity" aria-label="Active identity"><option value="" disabled ${!identity?'selected':''}>Sign in or choose an agent</option>${(identity && !identities.some(i=>i.principal_id===identity?.principal_id) ? [identity,...identities] : identities).map(i => `<option value="${e(i.token)}" ${identity?.token === i.token ? 'selected' : ''}>${e(i.name)} · ${e(i.kind)}</option>`).join('')}</select></label></header>
  <main>${loginPanel()}<div class="toolbar"><div><span class="badge">FAKE PROVIDER ONLY</span><p class="source-state">${identity ? `Tenant <span data-testid="tenant-id">${e(identity.tenant_id)}</span>` : 'Connecting to local API…'}</p></div><div class="actions">${button('refresh','Refresh state',false,'secondary')}<span class="source-state" data-testid="refreshed">${lastRefreshed ? `Read at ${e(lastRefreshed)}` : 'No authoritative state loaded'}</span></div></div>
  <div id="error" class="notice error" role="alert">${e(error)}</div><div id="feedback" class="notice" role="status">${e(feedback)}</div>
  <div class="toolbar"><label class="field">Your tasks<select id="task-select" aria-label="Your tasks"><option value="">New invoice task</option>${roots.map(r => `<option value="${e(r.root_id)}" ${r.root_id === rootId ? 'selected':''}>${e(r.root_id)}${r.lifecycle ? ` · ${e(r.lifecycle)}`:''}</option>`).join('')}</select></label>${rootId ? `<span class="digest" data-testid="root-id">Root ${e(rootId)}</span>` : ''}</div>
  <nav class="tabs" role="tablist" aria-label="Task views">${(['front','route','review','history','recovery'] as Tab[]).map(t=>`<button type="button" role="tab" id="tab-${t}" aria-selected="${tab===t}" aria-controls="panel">${{front:'Task & limits',route:'Executed route',review:'Exact review',history:'History',recovery:'Recovery'}[t]}</button>`).join('')}</nav>
  <section id="panel" role="tabpanel" aria-labelledby="tab-${tab}">${tab==='front'?front():tab==='route'?route():tab==='review'?exactReview():tab==='history'?history():recovery()}</section>
  <footer>Local fixture identities are for this isolated test environment. Provider acceptance and delivery are separate facts. Sending email cannot be undone by document restoration.</footer></main>`;
  bind();
}

function loginPanel(): string {
  return `<details class="card" ${identity ? '' : 'open'}><summary>Local operator sign-in</summary><p class="hint">Enter the bootstrap key generated by local setup. It is stored in .runtime/operator-bootstrap on the operator host. Human approval uses a separate session; agent tokens cannot create that authority.</p><form id="login-form" class="actions"><label class="field">Tenant<select id="login-tenant" ${busy?'disabled':''}><option value="a">Tenant A</option><option value="b">Tenant B</option></select></label><label class="field">Operator bootstrap key<input id="operator-key" type="password" autocomplete="off" required ${busy?'disabled':''}></label><button type="submit" ${busy?'disabled':''}>Sign in as human</button></form></details>`;
}
function front(): string {
  const invoice = invoices[0];
  if (!identity) return '<article class="card empty">Sign in to load the isolated tenant invoice and tasks.</article>';
  if (!task) return `<div class="grid"><article class="card"><span class="label">Curated invoice</span><h2>${e(invoice?.invoice_number ?? 'Invoice')}</h2><p>${e(invoice?.client_name ?? '')}</p><p class="amount">${e(invoice?.currency ?? '')} ${invoice ? quantity(invoice.total_amount_minor) : '—'} <small>minor units</small></p><dl><dt>Exact destination</dt><dd>${e(invoice?.mailbox ?? '')}</dd><dt>Source version</dt><dd class="digest">${e(invoice?.invoice_version_id ?? '')}</dd></dl></article><article class="card"><h2>Start a structured task</h2><p>Send this exact invoice snapshot to its curated billing contact. One shared send allowance; exact message approval follows confirmation.</p><div class="stack"><label class="field">Deterministic provider behavior<select id="fault"><option value="accept" ${fault==='accept'?'selected':''}>Accept and return receipt</option><option value="drop_response" ${fault==='drop_response'?'selected':''}>Accept, then lose the response</option></select></label><label class="field">Fake connector capability<select id="profile"><option value="qualified_fake" ${profile==='qualified_fake'?'selected':''}>Qualified fake replay</option><option value="conservative_fake" ${profile==='conservative_fake'?'selected':''}>Conservative: replay blocked</option></select></label>${button('draft','Create task draft',!invoice)}</div><p class="hint">This choice is bound into the task. Fake replay evidence does not qualify a live connector.</p></article></div>`;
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
function route(): string {
  if (!task?.plan_digest) return '<article class="card empty">Confirm the task and prepare its fixed route to inspect the executable IR.</article>';
  return `<article class="card"><h2>Immutable route executed by the runtime</h2><p>This is the server's frozen IR for this task. The minimal M1 view is read-only; positioning and display cannot grant execution authority.</p><dl><dt>Semantic digest</dt><dd class="digest" data-testid="plan-digest">${e(task.plan_digest)}</dd></dl><pre data-testid="executed-ir">${e(pretty(graph))}</pre><p class="hint">Approval barriers, typed inputs and effect bounds are enforced by the runtime and independent validator.</p></article>`;
}
function exactReview(): string {
  if (!review || !content) return '<article class="card empty">Prepare the fixed route to load the exact message and its review challenge.</article>';
  return `<div class="grid"><article class="card"><h2>Exact destinations</h2><dl class="destinations"><dt>From</dt><dd data-testid="sender">${e(content.sender)}</dd><dt>To</dt><dd data-testid="to">${content.to.map(e).join('<br>')||'(empty)'}</dd><dt>CC</dt><dd data-testid="cc">${content.cc.map(e).join('<br>')||'(empty)'}</dd><dt>BCC</dt><dd data-testid="bcc">${content.bcc.map(e).join('<br>')||'(empty)'}</dd></dl><div class="separator"></div><h3 data-testid="subject">${e(content.subject)}</h3><pre class="message" data-testid="body">${e(content.body)}</pre><p class="hint">Plain-text UTF-8 is the supported M1 message format. No remote content is loaded.</p>${content.html?`<details><summary>Exact HTML source</summary><pre>${e(content.html)}</pre></details>`:''}</article>
  <article class="card"><h2>Exact attachment</h2><dl><dt>Filename</dt><dd data-testid="attachment-name">${e(content.attachment.filename)}</dd><dt>Version</dt><dd class="digest">${e(content.attachment.version_id)}</dd><dt>Size</dt><dd data-testid="attachment-size">${quantity(content.attachment.byte_length)} bytes</dd><dt>SHA-256</dt><dd class="digest" data-testid="attachment-sha">${e(content.attachment.sha256)}</dd></dl><p class="notice ${verified?'':'error'}" data-testid="byte-verification">${verified?'Browser verified the exact attachment and provider request bytes.':'Byte verification failed. Approval is blocked.'}</p><a id="attachment-download" href="${e(attachmentUrl)}" download="${e(content.attachment.filename)}">Download exact attachment bytes</a><details><summary>Preview verified PDF</summary><iframe class="preview" title="Exact invoice attachment preview" sandbox="" src="${e(attachmentUrl)}"></iframe></details></article>
  <article class="card wide"><h2>Approve this exact operation</h2><p>One irreversible send · up to ${quantity(review.approval_max_attempts)} attempts · ${quantity(review.approval_max_request_bytes)} request bytes per approved envelope.</p><p class="hint">Commit before ${e(review.commit_before)} · Retry until ${e(review.retry_until)}. Approval may still be blocked by changed source, policy or budget.</p>${review.blocking_reason_codes.length?`<p class="notice warning">Blocked: ${e(review.blocking_reason_codes.join(', '))}</p>`:''}<label class="inline-check"><input id="review-check" type="checkbox" ${reviewChecked?'checked':''}${!verified?' disabled':''}>I reviewed every destination, the full message and the exact attachment above.</label><div class="actions">${button('approve','Approve exact message',!human()||!verified||!reviewChecked||!review.eligible)}${button('deny','Deny message',!human()||!review.eligible,'secondary')}</div>${!human()?'<p class="hint">Only a human fixture reviewer can approve. Agent identities cannot acquire human approval authority.</p>':''}<details><summary>Binding, exact request and source details</summary><dl><dt>Operation binding digest</dt><dd class="digest" data-testid="binding-digest">${e(review.binding_digest)}</dd><dt>Request digest</dt><dd class="digest" data-testid="request-digest">${e(content.request_digest)}</dd></dl><a id="request-download" href="${e(requestUrl)}" download="exact-provider-request.json">Download exact serialized provider request</a><pre>${e(pretty(review.operation_binding))}</pre><pre>${e(pretty(review.message))}</pre></details></article></div>`;
}
function history(): string {
  if(!task) return '<article class="card empty">Create a task to inspect committed events and accounting.</article>';
  return `<div class="grid"><article class="card"><h2>Committed history</h2><p class="hint">As of sequence ${e(run?.as_of_sequence)}. Earlier uncertainty is preserved when later evidence resolves it.</p><ol class="timeline" data-testid="events">${task.events.map(event=>`<li><strong>${e(event.event_type??event.kind??event.type??'Event')}</strong><span class="hint">${e(event.sequence??event.seq??'')} · ${e(event.created_at??event.occurred_at??event.recorded_at??'')}</span><details><summary>Durable event record</summary><pre>${e(pretty(event))}</pre></details></li>`).join('')||'<li>No committed events.</li>'}</ol></article><article class="card"><h2>Operations & attempts</h2><p>Provider acceptance is separate from mail-server delivery, which remains unobserved unless verified evidence arrives.</p><pre data-testid="operations">${e(pretty(task.operations))}</pre><pre data-testid="attempts">${e(pretty(task.attempts??[]))}</pre></article><article class="card wide"><h2>Current ledger</h2>${budgets()}</article></div>`;
}
function recovery(): string {
  if(!task) return '<article class="card empty">Create and confirm a task before preparing document recovery.</article>';
  const entries = task.recovery ?? [];
  return `<div class="grid"><article class="card wide"><h2>Protected document recovery</h2><p>Snapshot preparation verifies original bytes, pins dependencies and reserves a restore write before any overwrite. Restoration compares the current head atomically and creates a new version.</p>${button('snapshot','Prepare verified snapshot',!human()||run?.lifecycle==='DRAFT'||entries.length>0)}<details><summary>Current controlled document records</summary><pre data-testid="documents">${e(pretty(task.documents))}</pre></details></article>${entries.map((o,index)=>{
    const state=String(o.state??o.status??'PREPARED');
    const conflict=state==='CONFLICT';
    return `<article class="card wide" data-testid="obligation"><h3>Obligation ${e(o.obligation_id??o.id)}</h3><span class="badge" data-testid="recovery-state">${e(state)}</span>${conflict?'<div class="notice warning" data-testid="conflict-explanation"><strong>Automatic restore blocked: current head differs.</strong><p>The newer human edit is preserved. Snapshot/key pins and the restore hold remain protected.</p></div>':''}<dl><dt>Original / task-written / current heads</dt><dd class="digest">${e(o.original_version??o.original_version_id??o.original_head)} → ${e(o.expected_head??o.forward_version??o.forward_result_version_id??'not written')} → ${e(o.current_head??o.head_version_id??o.current_version_id??'see document record')}</dd></dl>${o.proposed_content?`<h3>Review exact proposed overwrite</h3><pre class="message" data-testid="proposed-content">${e(value(o.proposed_content))}</pre><p class="digest">Approval binding: ${e(o.forward_binding_digest)}</p>`:''}<div class="actions">${button(`overwrite-${index}`,'Approve exact overwrite',!human()||state!=='PREPARED')}${button(`human-edit-${index}`,'Create newer human edit',!human()||!['ACTIVE','RETAINED'].includes(state),'secondary')}${button(`restore-${index}`,'Restore original bytes',!human()||!['ACTIVE','RETAINED'].includes(state))}</div><p class="hint">A newer human edit is a separate fixture action. Restore never forces a changed head or borrows a second restore allowance.</p><details><summary>Snapshot, dependency pins and restore authority</summary><pre data-testid="recovery-details">${e(pretty(o))}</pre></details></article>`;
  }).join('')}</div>`;
}

function bind(): void {
  document.getElementById('login-form')?.addEventListener('submit', event=>{event.preventDefault(); const operator_key=(document.getElementById('operator-key') as HTMLInputElement).value; const tenant=(document.getElementById('login-tenant') as HTMLSelectElement).value; void action(async()=>{setIdentity('');const session=await api<{csrf:string;identity:Identity}>('/local/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operator_key,tenant})});identity=session.identity;setSession(session.csrf);rootId='';task=null;run=null;review=null;content=null;graph=null;reviewChecked=false;tab='front';await loadTenant();feedback='Human session established for the selected tenant.';});});
  const listen = (id:string, f:()=>void) => document.getElementById(id)?.addEventListener('click', f);
  document.getElementById('identity')?.addEventListener('change', async event => { identity=identities.find(i=>i.token===(event.target as HTMLSelectElement).value)!; setIdentity(identity!.token); rootId=''; task=null; run=null; review=null; content=null; graph=null; reviewChecked=false; error=''; feedback=''; tab='front'; await action(loadTenant); });
  document.getElementById('task-select')?.addEventListener('change', async event=>{rootId=(event.target as HTMLSelectElement).value; reviewChecked=false; await action(refresh);});
  for(const t of ['front','route','review','history','recovery'] as Tab[]) listen(`tab-${t}`,()=>{tab=t;render();});
  listen('refresh',()=>void action(refresh));
  document.getElementById('fault')?.addEventListener('change',event=>{fault=(event.target as HTMLSelectElement).value;});
  document.getElementById('profile')?.addEventListener('change',event=>{profile=(event.target as HTMLSelectElement).value;});
  document.getElementById('review-check')?.addEventListener('change',event=>{reviewChecked=(event.target as HTMLInputElement).checked; const approve=document.querySelector<HTMLButtonElement>('#approve');if(approve)approve.disabled=!human()||!verified||!reviewChecked||!review?.eligible||busy;});
  listen('draft',()=>void action(async()=>{const result=await command('/tasks/drafts',{template:'invoice.send_current',request_text:'Send this exact invoice snapshot to its curated billing contact.',slots:{fault,profile}},'0');rootId=result.entity_id;await refresh();feedback='Draft created. Confirm the exact task scope.';}));
  listen('confirm',()=>void perform(()=>command(`/tasks/${rootId}/confirm`,{draft_digest:task!.draft_digest},task!.revision,task!.draft_digest,task!.confirmation_challenge),'Task scope confirmed.'));
  listen('plan',()=>void perform(()=>command(`/tasks/${rootId}/plans`,{contract_revision:task!.revision,route_preference:'TEMPLATE'},task!.revision),'Fixed route prepared. Review its exact bytes.'));
  listen('approve',()=>void perform(()=>command(`/reviews/${review!.review_id}/decide`,{decision:'APPROVE'},review!.revision,review!.binding_digest,review!.challenge),'Exact human approval recorded. Final dispatch gates still apply.'));
  listen('deny',()=>void perform(()=>command(`/reviews/${review!.review_id}/decide`,{decision:'DENY'},review!.revision,review!.binding_digest,review!.challenge),'Message denied.'));
  listen('start',()=>void perform(()=>command(`/tasks/${rootId}/start`,{plan_digest:task!.plan_digest},task!.revision),'Dispatch command recorded. Refresh to read the worker outcome.'));
  listen('cancel',()=>void perform(()=>command(`/tasks/${rootId}/cancel`,{recovery_choice:'CONTINUE_VALID_RESTORE',reason:'Human cancelled forward work'},task!.revision),'Cancellation recorded; uncertain effects and recovery remain visible.'));
  listen('replay',()=>void perform(()=>command(`/local/operations/${op()!.operation_id}/replay`,{},task!.revision),'Same-operation replay requested.'));
  listen('snapshot',()=>void perform(()=>command(`/local/tasks/${rootId}/snapshot`,{},task!.revision),'Verified snapshot and restore capacity prepared.'));
  task?.recovery?.forEach((o,index)=>{
    const id=String(o.obligation_id??o.id);
    listen(`overwrite-${index}`,()=>void perform(()=>command(`/local/obligations/${id}/overwrite`,{approval_digest:o.forward_binding_digest},task!.revision),'Exact overwrite committed; original snapshot remains protected.'));
    listen(`human-edit-${index}`,()=>void perform(()=>command(`/local/documents/${o.document_id??o.target_document_id}/human-edit`,{},task!.revision),'A newer human edit is now the current head.'));
    listen(`restore-${index}`,()=>void perform(()=>command(`/obligations/${id}/restore`,{expected_head:o.expected_head??o.forward_version??o.forward_result_version_id},String(o.revision??task!.revision)),'Restore command completed. Inspect the authoritative recovery state.'));
  });
}
async function action(fn:()=>Promise<void>): Promise<void> {
  if(busy)return;
  busy=true;error='';feedback='';render();
  try{await fn();}catch(ex){error=errorText(ex instanceof Error?ex.message:String(ex));}finally{busy=false;render();}
}
async function perform(fn:()=>Promise<CommandResult>,message:string):Promise<void>{
  await action(async()=>{try{const result=await fn();feedback=result.reason_code?`${result.status}: ${result.reason_code}`:message;}finally{await refresh();}});
}
async function loadTenant():Promise<void>{
  const [catalog,list]=await Promise.all([api<{invoices:Invoice[]}>('/local/catalog'),api<{tasks:{root_id:string;lifecycle?:string}[]}>('/tasks')]);
  invoices=catalog.invoices;roots=list.tasks;await refresh();
}
async function refresh():Promise<void>{
  const list=await api<{tasks:{root_id:string;lifecycle?:string}[]}>('/tasks');roots=list.tasks;
  if(!rootId){task=null;run=null;review=null;content=null;graph=null;lastRefreshed=new Date().toLocaleTimeString();return;}
  [task,run]=await Promise.all([api<LocalTask>(`/local/tasks/${rootId}`),api<RunState>(`/tasks/${rootId}`)]);
  graph=task.plan_digest?await api<unknown>(`/tasks/${rootId}/graph`):null;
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
Object.assign(window,{steerArcoConformance:{canonical,digest,strictParse,parseUInt:(v:string)=>parseUInt(v).toString(),sha256}});
async function boot():Promise<void>{
  busy=true;render();
  try{const response=await api<{identities:Identity[]}>('/local/identities');identities=response.identities;try{const session=await api<{csrf:string;identity:Identity}>('/local/session');identity=session.identity;setSession(session.csrf);await loadTenant();}catch{identity=undefined;}}catch(ex){error=errorText(ex instanceof Error?ex.message:String(ex));}busy=false;render();
}
void boot();
