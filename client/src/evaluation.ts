import './evaluation.css';
import { strictParse,digest as wireDigest } from './contracts';
import { validateEvaluation } from './evaluation-contracts';
import type { JobRecord, JobView, ExactReview, CaseOption, VersionRecord, WorkflowProgram, Session, AdminResponse } from './evaluation-types';

// The operator renders server decisions. No browser state grants a permission.
const host = document.querySelector<HTMLDivElement>('#evaluation-app')!;
const base = '/v2/evaluation';
type Screen = 'setup'|'library'|'jobs'|'review'|'run'|'history'|'recovery'|'admin';
const screens: [Screen,string][] = [['setup','Setup & connections'],['library','Workflow library'],['jobs','Job front panel'],
  ['review','Exact review'],['run','Run & diagram'],['history','History & evidence'],['recovery','Recovery & incidents'],['admin','Administration']];
let session: Session|null=null, active: JobRecord|null=null, screen:Screen='setup';
let main:HTMLElement, notice:HTMLElement;
let uncertain: {path:string;payload:any;key:string}|null=null;
let draft:any=null, report:any=null, selectedNode:string|null=null, palette:any[]=[];
let selectedVersion:VersionRecord|null=null;
let actionDepth=0,rendering=false;
function busy() {
  const pending=actionDepth>0||rendering;
  host.setAttribute('aria-busy',String(pending));
  if(main)main.inert=pending;
  const nav=host.querySelector<HTMLElement>('nav');if(nav)nav.inert=pending;
}

function el<K extends keyof HTMLElementTagNameMap>(tag:K,...children:(Node|string|null|undefined)[]):HTMLElementTagNameMap[K] {
  const result=document.createElement(tag);
  for(const child of children) if(child!==null&&child!==undefined) result.append(typeof child==='string'?document.createTextNode(child):child);
  return result;
}
function box(className:string,...children:(Node|string|null|undefined)[]) {const result=el('div',...children);result.className=className;return result;}
function text(value:unknown) {return value===null||value===undefined?'—':String(value);}
function prettify(value:string) {return value.toLowerCase().replaceAll('_',' ').replace(/\b[a-z]/g,c=>c.toUpperCase());}
function badge(value:string,kind='') {const e=el('span',value);e.className='badge '+kind;return e;}
function paragraph(value:string,style='') {const e=el('p',value);e.className=style;return e;}
function code(value:unknown) {return el('pre',typeof value==='string'?value:JSON.stringify(value,null,2));}
function details(items:[string,unknown][]) {const list=el('dl');list.className='details-grid';for(const [k,v] of items)list.append(el('dt',k),el('dd',text(v)));return list;}
function card(title:string,...children:Node[]) {return box('card',el('h2',title),...children);}
function button(label:string,action:()=>Promise<void>|void,style='') {
  const b=el('button',label);b.type='button';b.className=style;
  b.onclick=()=>{b.disabled=true;actionDepth++;busy();Promise.resolve().then(action).catch(showError).finally(()=>{actionDepth--;busy();if(b.isConnected)b.disabled=false;});};return b;
}
function input(value='',type='text') {const n=el('input');n.type=type;n.value=value;return n;}
function choice(values:{value:string;label:string}[],value?:string) {const s=el('select');for(const v of values){const o=el('option',v.label);o.value=v.value;s.append(o);}if(value!==undefined)s.value=value;return s;}
let fieldSequence=0;
function field(label:string,control:HTMLElement) {
  control.id='evaluation-field-'+(++fieldSequence);
  const caption=el('label',label);caption.htmlFor=control.id;
  return box('field',caption,control);
}
function table(headers:string[],rows:(Node|string)[][]) {
  const t=el('table',el('thead',el('tr',...headers.map(v=>el('th',v)))));const body=el('tbody');
  for(const row of rows)body.append(el('tr',...row.map(v=>el('td',v))));t.append(body);return box('table-scroll',t);
}
function money(currency:string,minor:string) {
  const exponent=({USD:2,JPY:0,KWD:3} as Record<string,number>)[currency];
  if(exponent===undefined||!/^\d+$/.test(minor))return currency+' '+minor+' minor units';
  const amount=BigInt(minor),factor=10n**BigInt(exponent);
  return currency+' '+(amount/factor).toString()+(exponent?'.'+(amount%factor).toString().padStart(exponent,'0'):'');
}
function showError(error:any) {notice.hidden=false;notice.className='notice error';notice.textContent=error?.message||'Request failed. Refresh status before requesting another action.';}
function message(value:string) {notice.hidden=false;notice.className='notice';notice.textContent=value;}
async function request<T=any>(path:string,payload?:any,definition?:string,key?:string):Promise<T> {
  const headers:Record<string,string>={'Accept':'application/json'};
  const mutation=payload!==undefined;
  if(mutation){headers['Content-Type']='application/json';headers['X-CSRF-Token']=session?.csrf||'';headers['Idempotency-Key']=key||crypto.randomUUID();}
  const pending=mutation?{path,payload:structuredClone(payload),key:headers['Idempotency-Key']}:null;
  let response:Response;
  try{response=await fetch(path,{method:mutation?'POST':'GET',headers,credentials:'same-origin',body:mutation?JSON.stringify(payload):undefined});}
  catch{if(pending)uncertain=pending;throw Error('Reply unavailable. The request may have committed. Refresh status; repeating the identical request uses its original key.');}
  const value:any=strictParse(await response.text());
  if(!response.ok){if(value.view&&active)active={...active,view:validateEvaluation<JobView>(value.view,'JobView')};
    if(response.status===503&&pending)uncertain=pending;
    throw Error((value.code||'REQUEST_REFUSED')+': '+(value.message||'Refresh current state.'));}
  if(mutation&&path.startsWith(base+'/')){
    const receipt=validateEvaluation<any>(value.command_receipt,'CommandReceipt');
    if(receipt.command!==path||receipt.request_digest!==await wireDigest('evaluation-wire-request',payload))throw Error('COMMAND_RECEIPT_MISMATCH');
  }
  if(pending)uncertain=null;
  return definition?validateEvaluation<T>(value,definition):value;
}
async function updateJob(path:string,payload:any,key?:string) {active=await request<JobRecord>(path,payload,'JobRecord',key);}
function jobPath() {if(!active)throw Error('Choose a job first.');return base+'/jobs/'+active.job.root_id;}
async function refreshJob() {if(active)active=await request<JobRecord>(jobPath(),undefined,'JobRecord');}
async function navigate(next:Screen) {screen=next;location.hash=next;await render();}
function allowed(action:string) {return !!active?.view?.allowed_next_actions.includes(action as any);}
async function act(action:string,extra:Record<string,unknown>={}) {
  const payload=['prepare','run_workflow','resume_workflow','observe_refund','observe_notice','refresh_payment'].includes(action)?{}:
    {expected_view_revision:active?.view?.view_revision,...extra};
  await updateJob(jobPath()+'/actions/'+action,payload);await render();
}
function actionButton(action:string,label:string,extra:()=>Record<string,unknown>=()=>({}),style='') {
  const b=button(label,()=>act(action,extra()),style);b.disabled=!allowed(action);
  const reason=active?.view?.action_decisions.find(d=>d.action===action)?.reason||'PREPARATION_REQUIRED';
  const wrap=box('action',b,el('small',b.disabled?prettify(reason):'Current server decision: allowed'));
  return wrap;
}
function chooseJobPrompt() {main.append(box('empty','Choose or confirm a job in the front panel.',button('Open job front panel',()=>navigate('jobs'))));}

function shell() {
  const signOut=button('Sign out',async()=>{await request('/authority/logout',{});session=null;active=null;draft=null;report=null;login();});
  const brand=box('brand','SteerArco',el('small','Customer evaluation'));
  const top=box('topbar',brand,box('identity',badge('SIMULATOR','warning'),el('span',session?.identity.name||''),signOut));
  notice=box('notice');notice.hidden=true;notice.setAttribute('role','alert');
  const nav=el('nav');nav.className='nav';nav.setAttribute('aria-label','Operator views');
  for(const [id,label] of screens){const a=el('a',label);a.href='#'+id;a.onclick=e=>{e.preventDefault();navigate(id).catch(showError);};if(screen===id)a.setAttribute('aria-current','page');nav.append(a);}
  nav.append(box('profile','Synthetic identities only. External test services are not qualified. Real money and production are disabled.'));
  main=el('main');main.className='main';main.id='main';
  if(active)main.dataset.jobId=active.job.root_id;
  host.replaceChildren(top,notice,box('shell',nav,main));
}
function heading(title:string,description:string) {main.append(el('h1',title),paragraph(description,'muted'));}
function activeHeader() {
  if(!active)return;
  main.append(box('row spread',badge(active.job.case_id),button('Refresh job status',async()=>{await refreshJob();await render();})));
  main.append(details([['Job identifier',active.job.root_id],['Published workflow',active.job.workflow_digest]]));
  if(active.command_receipt)main.append(details([['Command receipt',active.command_receipt.command_id]]));
  if(uncertain)main.append(box('callout danger',paragraph('A reply was unavailable. No result should be inferred.'),
    button('Repeat identical request',async()=>{const p=uncertain!;await request(p.path,p.payload,undefined,p.key);await refreshJob();await render();})));
}

let renderQueue:Promise<void>=Promise.resolve();
function render():Promise<void> {
  const requested=screen;
  // Serialize view construction so a slow prior GET cannot append into a newer
  // screen. Mutations still use revision checks in the independent server.
  renderQueue=renderQueue.catch(()=>{}).then(async()=>{
    if(!session){login();return;}
    rendering=true;screen=requested;shell();busy();
    try{await ({setup:setupView,library:libraryView,jobs:jobsView,review:reviewView,run:runView,
      history:historyView,recovery:recoveryView,admin:adminView}[requested])();}catch(error){showError(error);}
    finally{rendering=false;busy();}
  });
  return renderQueue;
}
function login() {
  host.replaceChildren();notice=box('notice');notice.hidden=true;notice.setAttribute('role','alert');host.append(notice);
  const username=input('','text'),password=input('','password');username.autocomplete='username';password.autocomplete='current-password';
  username.required=true;password.required=true;
  const submit=el('button','Sign in');submit.type='submit';submit.className='primary';
  const form=el('form',el('h1','SteerArco'),badge('SIMULATOR EVALUATION','warning'),
    paragraph('Use your independently configured human account. Agent tokens cannot approve or publish.'),
    field('Username',username),field('Password',password),submit,
    paragraph('The synthetic owner publishes and approves jobs. The separate author edits workflows. Credentials are in the private setup file.','small muted'));
  form.className='card login';form.onsubmit=e=>{e.preventDefault();submit.disabled=true;
    request<any>('/authority/login',{username:username.value,password:password.value},'LoginResponse')
      .then(value=>{session={identity:value.identity,csrf:value.csrf};password.value='';return render();}).catch(showError).finally(()=>submit.disabled=false);};
  host.append(form);username.focus();
}

async function setupView() {
  heading('Setup & connections','Establish the profile and trusted case source before confirming a job.');
  main.append(box('grid',card('Deterministic provider',badge('SIMULATOR'),paragraph('Payments and notifications use an independent durable simulator. No external provider is contacted.'),
    details([['Payment account','sim-account'],['Notification account','sim-mail-account'],['Currencies','USD (2), JPY (0), KWD (3) decimal places'],['Primary physical calls','One per effect; mutation replay disabled']])),
    card('External test services',badge('NOT QUALIFIED','warning'),paragraph('Stripe test mode and external email qualification are a separate release gate. No mock connection is presented as a verified provider.'),paragraph('Supervised live use and production remain disabled.','small'))));
  main.append(card('Trusted synthetic cases',paragraph('The source is separate from proposals. A refresh reads the same synthetic cases and payment facts; it does not approve a job or change its exact amount.'),
    button('Refresh synthetic case fixtures',async()=>{await request(base+'/simulator/refresh_cases',{},'FixtureReceipt');await render();},'primary')));
  const cases=await request<any>(base+'/cases',undefined,'CasesResponse');
  main.append(table(['Case','Binding','Required workflow','Source'],cases.items.map((c:CaseOption)=>[
    c.case_id,money(c.context.currency,c.context.amount_minor)+' · '+c.context.charge,prettify(c.template_id),c.fresh?'Fresh until '+c.valid_until:'Expired — refresh source'])));
  try{const stats=await request<any>(base+'/simulator',undefined,'SimulatorStats');main.append(card('Independent provider counters',
    details([['Physical mutation calls',stats.physical_mutations.calls],['Recorded effects',stats.physical_mutations.effects],['Read calls',JSON.stringify(stats.reads)]])));}catch{main.append(paragraph('Provider fixture controls and counters require an owner account.','small muted'));}
  main.append(card('Next step',paragraph('Start from a reviewed template. A different human publishes each executable version. Publication does not grant job spending rights.'),
    button('Open workflow library',()=>navigate('library'))));
}

function statusPanel(v:JobView) {
  const entries:[string,string][]=[['Execution · refund',v.execution.refund],['Refund record',v.acceptance.refund_record],
    ['Financial processing',v.financial_processing],['Notification acceptance',v.acceptance.email],['Bank posting',v.bank_posting],
    ['Email delivery',v.email_delivery],['Goal',v.goal],['Disposition',v.disposition]];
  const grid=box('status-grid');for(const [name,value] of entries){const d=el('dl',el('dt',name),el('dd',prettify(value)));d.className='status-cell';grid.append(d);}
  const result=box('stack',grid);
  if(v.goal==='UNKNOWN'||Object.values(v.execution).some(x=>['OUTCOME_UNKNOWN','ATTEMPT_STARTED','CONSERVATIVE_SPENT'].includes(x)))
    result.append(box('callout danger','Unknown retains exposure and the original business identity. Reconcile the original attempt; do not resend or create a replacement effect.'));
  if(v.disposition==='CLOSED_UNCERTAIN')result.append(box('callout','Conservative closure records a disposition and spend. It does not establish what the provider did. Late facts remain separate.'));
  if(v.incident)result.append(box('callout danger','A qualified conflict or later failure opened an incident. No automatic refund, reversal or additional notice is authorized.'));
  return result;
}
function moneyPanel(v:JobView) {
  return card('Exposure & capacity',paragraph('Logical effect units and financial exposure are accounted separately. Retained liability can survive a closed window.'),
    table(['Dimension','Currency','Spent','Held','Window limit','Liability / ceiling'],v.liabilities.windows.map(w=>{
      const limit=v.liabilities.limits.find(l=>l.dimension_key===w.dimension_key&&l.currency===w.currency);
      return [w.dimension_key,w.currency,money(w.currency,w.spent),money(w.currency,w.held),money(w.currency,w.approved),limit?money(w.currency,limit.liability)+' / '+money(w.currency,limit.liability_ceiling):'—'];})),
    table(['Logical budget','Approved','Spent','Held'],v.budgets.filter(b=>b.scope_id===v.envelope.scope_id).map(b=>[b.dimension,b.approved,b.spent,b.held])),
    details([['Exposure revision digest',v.liabilities.exposure_digest],['Current view revision',v.view_revision],
      ['Account quarantined',v.liabilities.account?.quarantined?'Yes':'No'],['Account Stop',v.liabilities.account?.stopped?'Set':'Clear'],['Tenant Stop',v.tenant_stopped?'Set':'Clear']]));
}

async function jobsView() {
  heading('Job front panel','Confirm a trusted case and explicit limits. Agent nominations remain untrusted until an entitled human confirms them.');
  const [cases,versions,jobs,proposals]=await Promise.all([request<any>(base+'/cases',undefined,'CasesResponse'),request<any>(base+'/workflows/versions',undefined,'VersionsResponse'),
    request<any>(base+'/jobs',undefined,'JobsResponse'),request<any>(base+'/proposals',undefined,'ProposalsResponse')]);
  if(jobs.items.length)main.append(card('Existing jobs',table(['Case','Job','Open'],jobs.items.map((j:any)=>[j.case_id,j.root_id,
    button('Open '+j.case_id,async()=>{active=await request<JobRecord>(base+'/jobs/'+j.root_id,undefined,'JobRecord');await render();})]))));
  if(active){activeHeader();if(active.view){main.append(statusPanel(active.view),box('actions',
    button('Inspect exact review',()=>navigate('review'),'primary'),button('Open run diagram',()=>navigate('run')),button('Open recovery',()=>navigate('recovery'))),moneyPanel(active.view));}
    else main.append(card('Confirmed, awaiting preparation',paragraph('No effect request has been approved. Trusted code will prepare the exact requests for review.'),
      button('Prepare exact bundle',async()=>{await act('prepare');await navigate('run');},'primary')));}
  if(proposals.items.length){main.append(card('Agent nominations',...proposals.items.map((p:any)=>box('card',
    details([['Case',p.case_id],['Workflow',p.workflow_digest],['Agent',p.actor_id],['Bound job',p.root_id]]),
    el('strong','UNTRUSTED agent note'),box('untrusted',p.note),
    p.root_id?paragraph('Already bound to a human-confirmed job.'):button('Review nomination '+p.case_id,async()=>{await jobForm(cases.items,versions.items,p);})) )));}
  await jobForm(cases.items,versions.items);
}
async function jobForm(cases:CaseOption[],versions:any[],proposal?:any,replacement=false) {
  if(!cases.length){main.append(box('empty','No entitled trusted cases are available. An owner must grant case access separately from agent pairing.'));return;}
  document.querySelector('#create-job-card')?.remove();
  const caseSelect=choice(cases.map(c=>({value:c.case_id,label:c.case_id+' · '+money(c.context.currency,c.context.amount_minor)})),proposal?.case_id);
  const versionSelect=choice([]),limit=input('5000'),deadline=input(new Date(Date.now()+3600_000).toISOString()),agent=input(proposal?.actor_id||'');
  limit.inputMode='numeric';const bindings=box(''),limits=box('grid');let chosenVersion:VersionRecord|null=null;const budgets:Record<string,HTMLInputElement>={};
  let windowId='';
  try{const admin=await request<AdminResponse>(base+'/admin',undefined,'AdminResponse');const cur=cases.find(c=>c.case_id===caseSelect.value)!.context.currency;
    windowId=admin.items.windows.find(w=>w.dimension_key==='tenant'&&w.currency===cur&&Date.parse(w.ends_at)>Date.now())?.window_id||'';}catch{}
  const window=input(windowId);
  const chooseVersion=async()=>{if(!versionSelect.value)return;chosenVersion=await request<VersionRecord>(base+'/workflows/version/'+versionSelect.value,undefined,'VersionRecord');
    limits.replaceChildren();for(const [name,value] of Object.entries(chosenVersion.compiled.maximum_costs)){const i=input(value);i.inputMode='numeric';budgets[name]=i;limits.append(field(name.replaceAll('_',' '),i));}};
  const chooseCase=async()=>{const c=cases.find(x=>x.case_id===caseSelect.value)!;
    bindings.replaceChildren(details([['Canonical account',c.context.account],['Charge',c.context.charge],['Amount',money(c.context.currency,c.context.amount_minor)],
      ['Contact',c.context.contact],['Contact revision',c.context.contact_revision],['Case / eligibility revision',c.context.eligibility_revision],
      ['Required obligations',c.template_id],['Trusted source',c.fresh?'Fresh until '+c.valid_until:'Expired: refresh synthetic source'],['Case digest',c.case_digest]]));
    limit.value=(BigInt(c.context.amount_minor)+BigInt(c.context.fee_ceiling_minor||'0')).toString();
    versionSelect.replaceChildren();for(const v of versions.filter(v=>!v.revoked&&v.template_id===c.template_id)){const o=el('option',v.name+' · '+v.digest);o.value=v.digest;versionSelect.append(o);}
    if(proposal?.workflow_digest)versionSelect.value=proposal.workflow_digest;await chooseVersion();};
  caseSelect.onchange=()=>chooseCase().catch(showError);versionSelect.onchange=()=>chooseVersion().catch(showError);
  const confirm=input('','checkbox');
  const submit=button(replacement?'Confirm unstarted replacement':'Confirm this job',async()=>{
    if(!confirm.checked)throw Error('Confirm the trusted binding and limits before creating authority.');
    if(!chosenVersion)throw Error('Select a compatible published version.');
    const c=cases.find(x=>x.case_id===caseSelect.value)!;
    const payload={case_id:c.case_id,case_digest:c.case_digest,template_digest:c.template_digest,workflow_digest:chosenVersion.digest,
      window_id:window.value,exposure_limit_minor:limit.value,budgets:Object.fromEntries(Object.entries(budgets).map(([k,v])=>[k,v.value])),
      deadline:deadline.value,agent_id:agent.value||null,proposal_id:proposal?.proposal_id||null};
    validateEvaluation(payload,'CreateJob');
    await updateJob(replacement?jobPath()+'/reprepare':base+'/jobs',replacement?{expected_view_revision:active!.view!.view_revision,job:payload}:payload);
    await navigate('jobs');message('Confirmed. Prepare the exact requests, then review and approve the bundle separately.');
  },'primary');
  const form=card(replacement?'Re-prepare wholly unstarted work':proposal?'Confirm nominated case':'Confirm a new job',
    field('Trusted case',caseSelect),field('Published workflow',versionSelect),bindings,
    box('grid',field('Financial window',window),field('Maximum exposure (minor units, including fees)',limit),field('Deadline (UTC ISO timestamp)',deadline)),
    el('h3','Logical capacity ceilings'),limits,field('Explicit agent delegation (principal UUID, optional)',agent),
    paragraph('Pairing, publishing and observing evidence do not grant spending rights. This confirmation fixes the source binding and limits; exact request approval follows.','small muted'),
    el('label',confirm,' I confirm this trusted case, account, amount, currency, contact, deadline, limits and explicit delegation.'),submit);
  form.id='create-job-card';main.append(form);await chooseCase();
  if(proposal||replacement)form.scrollIntoView({block:'start',behavior:'smooth'});
}

async function reviewView() {
  heading('Exact review','Review the complete immutable requests together. Approval never substitutes a changed amount or destination.');
  if(!active?.view){chooseJobPrompt();return;}await refreshJob();activeHeader();
  const review=await request<ExactReview>(jobPath()+'/review',undefined,'ExactReview'),v=review.view;active={...active!,view:v};
  main.append(card('Payment inspection',details([['Fresh',v.payment_observation.fresh?'Yes':'No'],['Valid until',v.payment_observation.valid_until]]),
    paragraph('Refresh after a queue or review delay. A refresh observes the original payment and does not change approved amounts or create authority.'),
    actionButton('refresh_payment','Refresh payment predicate')));
  main.append(card('Confirmed business binding',details([['Case',v.case.case_id],['Eligibility revision',v.case.eligibility_revision],['Account',v.case.account],['Environment',v.case.environment],
    ['Charge',v.case.charge],['Amount',money(v.case.currency,v.case.amount_minor)+' ('+v.case.amount_minor+' minor units)'],['Fee ceiling',money(v.case.currency,v.case.fee_ceiling_minor||'0')],
    ['Exact recipient',v.case.contact],['Contact revision',v.case.contact_revision],['Workflow pin',v.workflow_pin],['Policy epoch',v.envelope.policy_epoch],
    ['Bundle digest',v.bundle_digest],['Profile',v.profile],['Review expires',review.review_until]])));
  for(const effect of review.body.effects){const r=effect.request;
    main.append(card(effect.role==='refund'?'Exact refund request':'Exact notification request',details([
      ['Method',r.method],['Destination',r.destination],['Account',r.account],['Account revision',r.account_revision],['Adapter digest',r.adapter_digest],
      ['Verifier digest',r.verifier_digest],['Request digest',effect.request_digest],['Payload SHA-256',effect.payload_sha256],['Request bytes',effect.request_bytes],
      ['Qualification',r.qualification]]),el('h3','Nonsecret headers'),code(r.headers),el('h3','Complete payload'),code(r.body)));
  }
  main.append(moneyPanel(v),box('callout','A created refund record is not issuance. The notice can run only after a matched issuance observation. Bank posting and email delivery remain separate, unobserved facts.'));
  const check=input('','checkbox');const approve=button('Approve exact bundle',async()=>{
    if(!check.checked)throw Error('Acknowledge the exact requests before approval.');
    await updateJob(jobPath()+'/actions/approve_bundle',{bundle_id:v.bundle_id,digest:v.bundle_digest,challenge_digest:review.challenge_digest,expected_view_revision:v.view_revision});
    await navigate('run');message('Exact bundle approved. Reserve the selected branch before requesting execution.');
  },'primary');approve.disabled=!allowed('approve_bundle');
  main.append(box('sticky',box('review-check',check,el('label','I reviewed the full account, charge, amount, currency, recipient, payloads, limits and exact digests.')),
    box('row',approve,button('Open run diagram',()=>navigate('run'))),
    paragraph(review.approval?'This bundle already has an exact approval.':v.action_decisions.find(d=>d.action==='approve_bundle')?.reason||'','small muted')));
  // Explicit label association preserves keyboard and screen-reader access.
  check.id='exact-review-confirm';(check.nextElementSibling as HTMLLabelElement).htmlFor=check.id;
}

function diagram(program:any,layout:Record<string,{x:string;y:string}>={},activeNode?:string,onSelect?:(id:string)=>void) {
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  const nodes:any[]=program.nodes||[],positions:Record<string,{x:number;y:number}>={};let width=760,height=150;
  for(let i=0;i<nodes.length;i++){const p=layout[nodes[i].id];const pos=p?{x:Number(p.x),y:Number(p.y)}:{x:20+(i%3)*245,y:25+Math.floor(i/3)*115};
    positions[nodes[i].id]=pos;width=Math.max(width,pos.x+240);height=Math.max(height,pos.y+110);}
  svg.setAttribute('width',String(width));svg.setAttribute('height',String(height));svg.setAttribute('role','group');svg.setAttribute('aria-label','Typed workflow diagram');
  const make=(name:string,attrs:Record<string,string>,label?:string)=>{const e=document.createElementNS(ns,name);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(label)e.textContent=label;return e;};
  for(const n of nodes){const a=positions[n.id];let index=0;for(const [outcome,target]of Object.entries(n.outcomes||{})){const b=positions[String(target)];if(!b)continue;
    svg.append(make('path',{d:`M${a.x+110} ${a.y+58} C${a.x+110} ${a.y+95},${b.x+110} ${b.y-25},${b.x+110} ${b.y}`,class:'edge'}));
    svg.append(make('text',{x:String(a.x+112),y:String(a.y+76+index*12),class:'edge-label'},outcome+' → '+String(target)));index++;}}
  for(const n of nodes){const p=positions[n.id];const g=make('g',{class:'node'+(n.id===activeNode?' active':'')+(n.id===selectedNode&&onSelect?' selected':''),transform:`translate(${p.x},${p.y})`});
    g.append(make('rect',{width:'220',height:'58',rx:'8'}),make('text',{x:'12',y:'22'},n.id),make('text',{x:'12',y:'42'},n.block.name));
    if(onSelect){g.setAttribute('tabindex','0');g.setAttribute('role','button');g.setAttribute('aria-label','Edit block '+n.id);
      g.addEventListener('click',()=>onSelect(n.id));g.addEventListener('keydown',(e:any)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();onSelect(n.id);}});}svg.append(g);}
  return box('diagram',svg);
}

async function runView() {
  heading('Run & diagram','The published program controls admission. The current step and front panel come from the same immutable version.');
  if(!active){chooseJobPrompt();return;}await refreshJob();activeHeader();
  if(!active.view){main.append(button('Prepare exact bundle',()=>act('prepare'),'primary'));return;}
  const v=active.view;main.append(statusPanel(v));
  if(v.workflow){const version=await request<VersionRecord>(base+'/workflows/version/'+v.workflow.run.workflow_digest,undefined,'VersionRecord');
    main.append(card('Current governed step',details([['Node',v.workflow.run.node_id],['State',v.workflow.run.state],['Published digest',version.digest],['Observation reads',v.workflow.run.observation_reads+' / '+v.workflow.observation_limit]]),
      diagram(version.program,version.layout.layout,v.workflow.run.node_id)));}
  main.append(box('actions',button('Open exact review',()=>navigate('review')),
    actionButton('refresh_payment','Refresh payment predicate'),
    actionButton('reserve_branch','Reserve selected branch'),actionButton('run_workflow','Continue workflow',()=>({}),'primary'),
    actionButton('resume_workflow','Resume original observation'),actionButton('stop','Stop this job',()=>({}),'danger')),
    moneyPanel(v));
  await simulatorControls();
}

async function simulatorControls() {
  if(!active?.view)return;
  const root=active.job.root_id;
  const processing=choice(['PENDING','ISSUED','FAILED','UNKNOWN'].map(v=>({value:v,label:prettify(v)})),'ISSUED');
  const role=choice([{value:'refund',label:'Refund'},{value:'notice',label:'Notice'}]);
  const fault=choice(['normal','refuse','lose_reply','invalid_receipt'].map(v=>({value:v,label:prettify(v)})));
  const remaining=input('4000');remaining.inputMode='numeric';
  const readRole=choice([{value:'refund',label:'Refund'},{value:'notice',label:'Notice'}]);
  const available=choice([{value:'false',label:'Unavailable (retain unknown)'},{value:'true',label:'Available for pinned readback'}]);
  main.append(card('Synthetic provider controls',badge('SIMULATOR ONLY','warning'),
    paragraph('These owner-only controls change the independent synthetic source. SteerArco must read and qualify the resulting facts; changing a fixture does not approve or settle a job.'),
    box('grid',box('stack',field('Synthetic refund processing state',processing),button('Set synthetic processing state',async()=>{
      await request(base+'/simulator/processing',{root_id:root,state:processing.value},'FixtureReceipt');message('Synthetic source changed. Resume or reconcile the original observation to read it.');})),
    box('stack',field('Unstarted effect',role),field('Synthetic fault',fault),button('Set fault before attempt',async()=>{
      await request(base+'/simulator/fault',{root_id:root,role:role.value,mode:fault.value},'FixtureReceipt');message('Fault recorded in the independent simulator.');})),
    box('stack',field('Synthetic refundable balance (minor units)',remaining),button('Set synthetic balance',async()=>{
      await request(base+'/simulator/payment_balance',{root_id:root,refundable_minor:remaining.value},'FixtureReceipt');message('Synthetic balance changed. Refresh payment evidence to evaluate the unchanged exact request.');})),
    box('stack',field('Readback effect',readRole),field('Synthetic readback availability',available),button('Set synthetic readback availability',async()=>{
      await request(base+'/simulator/read_availability',{root_id:root,role:readRole.value,available:available.value==='true'},'FixtureReceipt');
      message('Synthetic readback availability changed. Original identity and possible exposure are unchanged.');})))));
}

async function historyView() {
  heading('History & evidence','Inspect the original binding, recorded facts and accounting. Evidence is data and cannot authorize another effect.');
  if(!active?.view){chooseJobPrompt();return;}await refreshJob();activeHeader();
  const record=await request<any>(jobPath()+'/evidence',undefined,'EvidenceRecord');main.append(statusPanel(record.view));
  const s=record.snapshot;
  main.append(card('Qualified observations',table(['Operation','Processing state','Sequence','Evidence'],(s.observations||[]).map((o:any)=>[o.operation_id||'Refund',o.body?.state||o.state||'',o.body?.sequence||'',code(o)]))),
    card('Immutable workflow steps',table(['Revision','Node','Outcome','Evidence digest'],(s.workflow_steps||[]).map((step:any)=>[step.revision,step.node_id,step.outcome,step.evidence_digest]))),
    card('Provider receipts',...(s.receipts||[]).map((r:any)=>code(r))),
    card('Original entitlement',details(Object.entries(s.entitlement||{}))),
    card('Exportable evidence',paragraph('This export contains synthetic case/contact data, exact nonsecret requests and kernel records. It contains no provider credentials.'),
      button('Download synthetic evidence',()=>{const blob=new Blob([JSON.stringify(record,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);
        const link=el('a');link.href=url;link.download='steerarco-evidence-'+active!.job.root_id+'.json';link.click();URL.revokeObjectURL(url);}),code(s)));
}

async function recoveryView() {
  heading('Recovery & incidents','Keep uncertainty, exposure and disposition separate. Every read targets the original effect; no recovery action resends it.');
  if(!active?.view){chooseJobPrompt();return;}await refreshJob();activeHeader();const v=active!.view!;
  main.append(statusPanel(v),moneyPanel(v));
  const reason=input('');reason.placeholder='Reason for the audited owner decision';
  const exposure=()=>({reason:reason.value,exposure_digest:v.liabilities.exposure_digest});
  main.append(card('Bounded readback',paragraph('Stop does not establish no effect. A missing record remains unknown. Only a matched, pinned-verifier receipt changes factual acceptance.'),
    box('actions',actionButton('observe_refund','Reconcile original refund'),actionButton('observe_notice','Reconcile original notice'),
      actionButton('refresh_payment','Refresh payment predicate'),actionButton('resume_workflow','Resume original observation'))));
  main.append(card('Stop & retained exposure',box('actions',actionButton('stop','Stop this job',()=>({}),'danger'),
    actionButton('stop_account','Stop payment account',()=>({}),'danger'),actionButton('stop_tenant','Stop tenant',()=>({}),'danger'))));
  main.append(card('Owner decisions',field('Audited recovery reason',reason),
    paragraph('Acknowledgment checks the current exposure digest and account revision. Conservative closure retains the consumed identity and possible liability; a late fact does not reopen the job.'),
    box('actions',actionButton('acknowledge_quarantine','Acknowledge current quarantine',()=>({...exposure(),expected_revision:v.liabilities.account?.revision})),
      actionButton('close_unknown','Conservatively close unknown refund',exposure),actionButton('close_notice_unknown','Conservatively close unknown notice',exposure))));
  const replacement=button('Review unstarted replacement',async()=>{
    const [cases,versions]=await Promise.all([request<any>(base+'/cases',undefined,'CasesResponse'),request<any>(base+'/workflows/versions',undefined,'VersionsResponse')]);
    await jobForm(cases.items.filter((c:CaseOption)=>c.case_id===v.case.case_id),versions.items,undefined,true);});
  replacement.disabled=!allowed('authorize_reprepare');
  main.append(card('Re-prepare before any attempt',paragraph('A wholly unstarted request may be replaced under the same business entitlement. A new confirmed root and fresh exact approval are required. Started or unknown effects cannot use this path.'),replacement),
    card('Conflicts & retained facts',paragraph('Inspect conflicting receipts and incident history. An operator cannot turn an untrusted assertion or missing record into no effect.'),button('Inspect original evidence',()=>navigate('history'))));
  await simulatorControls();
}

async function libraryView() {
  heading('Workflow library','Assemble a bounded program from reviewed typed blocks. A different human must publish each immutable version.');
  const [catalog,versions]=await Promise.all([request<any>(base+'/workflows/palette',undefined,'PaletteResponse'),request<any>(base+'/workflows/versions',undefined,'VersionsResponse')]);palette=catalog.blocks;
  main.append(box('row',...catalog.templates.map((p:WorkflowProgram)=>button('Open '+(p.template_id==='refund_only-v1'?'refund-only':'refund + notice')+' template',async()=>{
    draft={draft_id:crypto.randomUUID(),revision:'0',program:structuredClone(p),layout:{},base_digest:null};report=null;selectedNode=null;await render();},'primary'))));
  main.append(paragraph('Start with a template, add an amount guard, configure supported inputs/outcome links, validate, simulate and review the authority diff. Layout never changes executable meaning.','muted'));
  main.append(card('Published versions',...versions.items.map((v:any)=>box('row spread',box('',el('strong',v.name),paragraph(v.digest,'small code'),badge(v.revoked?'REVOKED':'PUBLISHED',v.revoked?'warning':'')),
    button('Inspect '+v.name,async()=>{selectedVersion=await request<VersionRecord>(base+'/workflows/version/'+v.digest,undefined,'VersionRecord');await render();})))));
  try{const drafts=await request<any>(base+'/workflows/drafts',undefined,'DraftsResponse');if(drafts.items.length)main.append(card('Drafts awaiting independent publication',...drafts.items.map((d:any)=>
    button('Open draft '+d.program.name+' · revision '+d.revision,async()=>{draft=d;report=null;selectedNode=null;await render();}))));}catch{}
  if(selectedVersion){const v=selectedVersion;main.append(card('Immutable version · '+v.name,details([['Digest',v.digest],['Author',v.author_id],['Publisher',v.publisher_id],['Registry',v.registry_digest]]),
    diagram(v.program,v.layout.layout),box('row',button('Create editable copy',async()=>{draft={draft_id:crypto.randomUUID(),revision:'0',program:structuredClone(v.program),layout:structuredClone(v.layout.layout),base_digest:v.digest};report=null;selectedVersion=null;await render();}),
      button('Revoke this version',async()=>{await request(base+'/workflows/revoke',{digest:v.digest,reason:'Operator security revocation'});selectedVersion=null;await render();},'danger'))));
    const block=choice(v.program.nodes.map(n=>({value:n.id,label:n.id}))),x=input('20'),y=input('25');
    const position=()=>{const p=v.layout.layout[block.value]||{x:'20',y:'25'};x.value=p.x;y.value=p.y;};block.onchange=position;position();
    main.append(card('Published diagram layout',paragraph('An author may reposition blocks. The executable digest and approved requests stay pinned.'),
      box('grid',field('Published block',block),field('Published layout x',x),field('Published layout y',y)),
      button('Save published layout',async()=>{const payload={digest:v.digest,expected_revision:v.layout.revision,layout:{...v.layout.layout,[block.value]:{x:x.value,y:y.value}}};
        validateEvaluation(payload,'SaveLayout');selectedVersion=await request<VersionRecord>(base+'/workflows/layout',payload,'VersionRecord');
        await render();message('Layout saved. Executable digest: '+selectedVersion!.digest);})));}
  if(draft)await editor();
}

async function editor() {
  const program=draft.program as WorkflowProgram;
  const name=input(program.name);name.onchange=()=>{program.name=name.value;report=null;};
  const form=card('Constrained workflow editor',field('Workflow name',name),details([['Draft identifier',draft.draft_id],['Draft revision',draft.revision],['Independent obligation template',program.template_id]]));main.append(form);
  const invalidate=()=>{report=null;};
  const addGuard=button('Add amount guard',async()=>{
    const registry=palette.find(b=>b.name==='policy.amount_at_most'),failed=palette.find(b=>b.name==='terminal.failed');
    let id='guard';while(program.nodes.some(n=>n.id===id))id+='x';const confirm=program.nodes.find(n=>n.block.name==='case.confirm');if(!confirm)throw Error('A confirmed case block is required.');
    const next=confirm.outcomes.confirmed;confirm.outcomes.confirmed=id;
    const ref=(b:any)=>({name:b.name,version:b.version,digest:b.digest});
    program.nodes.push({id,block:ref(registry),inputs:{case:{node:confirm.id,port:'case'}},outcomes:{allowed:next,denied:id+'_denied'},config:{maximum_minor:'10000'}},
      {id:id+'_denied',block:ref(failed),inputs:{},outcomes:{},config:{reason:'AMOUNT_LIMIT'}} as any);
    selectedNode=id;invalidate();await render();
  });
  form.append(box('row',addGuard,button('Save draft',async()=>{
    const payload:any={draft_id:draft.draft_id,expected_revision:draft.revision,program,layout:draft.layout};if(draft.base_digest)payload.base_digest=draft.base_digest;
    draft=await request(base+'/workflows/draft',payload,'DraftRecord');report=null;await render();message('Draft saved. It creates no job authority.');},'primary')));
  const graph=diagram(program,draft.layout,undefined,id=>{selectedNode=id;render().catch(showError);});const configuration=box('card');
  const node=program.nodes.find(n=>n.id===selectedNode);
  if(node){const block=palette.find(b=>b.name===node.block.name);configuration.append(el('h3','Block · '+node.id),paragraph(node.block.name+' / '+node.block.version,'small'),
    details([['Effect class',block?.kind],['Reviewed block digest',node.block.digest]]));
    for(const [key,value]of Object.entries(node.config)){if(typeof value!=='string')continue;const control=input(value);control.onchange=()=>{(node.config as any)[key]=control.value;invalidate();};configuration.append(field(key.replaceAll('_',' '),control));}
    for(const [port,expected]of Object.entries(block?.inputs||{}) as [string,any][]){const options:{value:string;label:string}[]=[];
      for(const [key,c]of Object.entries(program.controls) as [string,any][])if(c.type===expected.type)options.push({value:JSON.stringify({control:key}),label:'Control '+key+' · '+c.provenance});
      for(const source of program.nodes){const definition=palette.find(b=>b.name===source.block.name);for(const [out,p]of Object.entries(definition?.outputs||{}) as [string,any][])
        if(p.type===expected.type)options.push({value:JSON.stringify({node:source.id,port:out}),label:source.id+'.'+out+' · '+p.provenance});}
      const select=choice(options,JSON.stringify(node.inputs[port]));select.onchange=()=>{node.inputs[port]=JSON.parse(select.value);invalidate();};configuration.append(field('Input '+port+' ('+expected.type+')',select));}
    for(const outcome of block?.outcomes||[]){const select=choice([{value:'',label:'Missing handler (validation will refuse)'},...program.nodes.map(n=>({value:n.id,label:n.id+' · '+n.block.name}))],node.outcomes[outcome]||'');
      select.onchange=()=>{if(select.value)node.outcomes[outcome]=select.value;else delete node.outcomes[outcome];invalidate();};configuration.append(field('Outcome '+outcome,select));}
    const position=draft.layout[node.id]||{x:'20',y:'25'},x=input(position.x),y=input(position.y);
    configuration.append(box('grid',field('Layout x',x),field('Layout y',y)),button('Move block (layout only)',async()=>{
      if(!/^\d{1,5}$/.test(x.value)||!/^\d{1,5}$/.test(y.value)||BigInt(x.value)>10000n||BigInt(y.value)>10000n)throw Error('Layout coordinates must be integers from 0 to 10000.');
      draft.layout[node.id]={x:x.value,y:y.value};await render();}),button('Remove selected block',async()=>{program.nodes=program.nodes.filter(n=>n.id!==node.id);selectedNode=null;invalidate();await render();},'danger'));
  }else configuration.append(paragraph('Select a block in the diagram to configure its typed inputs, exhaustive outcomes and position.'));
  form.append(box('editor',graph,configuration));
  const validate=button('Validate saved draft',async()=>{report=await request(base+'/workflows/validate',{draft_id:draft.draft_id},'ValidationReport');await render();message('Static and independent validation passed. This is not execution authority.');});
  const scenario=choice(['issued','pending','refund_failed','refund_unknown','notice_failed','notice_unknown','source_unknown'].map(v=>({value:v,label:prettify(v)})));
  const simulationAmount=input('5000');simulationAmount.inputMode='numeric';
  const simulate=button('Simulate saved draft',async()=>{report=await request(base+'/workflows/simulate',
    {draft_id:draft.draft_id,scenario:scenario.value,amount_minor:simulationAmount.value},'ValidationReport');await render();});
  validate.disabled=simulate.disabled=draft.revision==='0';form.append(box('row',validate),
    box('grid',field('Synthetic simulation outcome',scenario),field('Synthetic simulation amount (minor units)',simulationAmount)),simulate);
  if(report){form.append(card('Validation & authority diff',badge('VALIDATED'),details([['Candidate digest',report.compiled.digest],['Bounded paths',report.compiled.validation.paths],
    ['Required effects',report.compiled.effect_roles.join(', ')],['Goal predicates',report.compiled.terminal_predicates.join(', ')],['Creates authority','No']]),
    code(report.authority_diff),report.simulation?box('callout info',paragraph('Explanation-only simulation under '+prettify(report.simulation.scenario)+': no provider calls and no authority created.'),
      table(['Block','Synthetic outcome'],report.simulation.trace.map((s:any)=>[s.node_id,s.outcome])),paragraph('Terminal: '+report.simulation.terminal)):
      paragraph('Publication revalidates the saved draft and its revision.','small'),
    button('Publish immutable version',async()=>{selectedVersion=await request<VersionRecord>(base+'/workflows/publish',{draft_id:draft.draft_id,expected_revision:report.revision,digest:report.compiled.digest},'VersionRecord');draft=null;report=null;await render();message('Immutable version published. Job confirmation and exact approval remain separate.');},'primary')));}
  const advanced=el('details',el('summary','Advanced: import/export the constrained program'));const json=el('textarea');json.value=JSON.stringify(program,null,2);json.rows=14;
  advanced.append(paragraph('This accepts only the constrained, versioned workflow language. Arbitrary code, URLs, unsafe inputs and unhandled outcomes are refused.','small'),field('Constrained program JSON',json),button('Load constrained program into draft',async()=>{
    draft.program=validateEvaluation(strictParse(json.value),'WorkflowProgram');report=null;selectedNode=null;await render();}));form.append(advanced);
}

async function adminView() {
  heading('Administration','Roles, explicit grants and ceilings are independent human decisions. Changes are revision checked and audited.');
  const admin=(await request<AdminResponse>(base+'/admin',undefined,'AdminResponse')).items;
  main.append(card('Current authority',details([['Policy epoch',admin.policy_epoch],['Tenant Stop',admin.tenant_stopped?'Set':'Clear'],['Financial configuration digest',admin.configuration_digest]]),
    admin.tenant_stopped?button('Release tenant Stop',async()=>{await request(base+'/authority/control/tenant_stop_release',{expected_policy_epoch:admin.policy_epoch});await render();},'danger'):paragraph('Tenant Stop is clear. A job’s final admission still checks its own scope, approval, evidence and capacity.','small')));
  main.append(card('Memberships & workflow roles',table(['Principal','Kind / role','Revision','Explicit entitlement'],admin.memberships.map(m=>[m.principal_id,m.principal_kind+' / '+m.role,m.revision,code(m.entitlement)])),
    table(['Principal','Capability','State'],admin.workflow_roles.map(r=>[r.principal_id,r.capability,r.revoked_at?'Revoked':'Current']))));
  const principal=input(''),kind=choice([{value:'AGENT',label:'Agent'},{value:'HUMAN',label:'Human'}]),role=choice(['agent','owner','admin','reviewer','viewer'].map(v=>({value:v,label:prettify(v)})));
  const revision=input('0'),clients=input(''),evaluation=input('','checkbox');
  const grant=card('Explicit membership grant',paragraph('Pairing grants no case access. Set the current membership revision and exact client IDs; a per-job delegation and exact approval are still required.'),
    field('Principal UUID',principal),box('grid',field('Principal kind',kind),field('Membership role',role),field('Expected membership revision',revision)),field('Entitled client UUIDs (comma separated)',clients),
    el('label',evaluation,' Enable evaluation proposal capability'),button('Record explicit membership grant',async()=>{
      await request(base+'/authority/control/membership',{principal_id:principal.value,kind:kind.value,role:role.value,expected_revision:revision.value,
        entitlement:{evaluation:evaluation.checked,client_ids:clients.value.split(',').map(v=>v.trim()).filter(Boolean)}});await render();},'primary'));
  const capability=choice(['author','publisher','job_approver'].map(v=>({value:v,label:prettify(v)})));grant.append(field('Separate workflow capability',capability),
    button('Grant workflow capability to human',async()=>{await request(base+'/authority/control/workflow_role',{principal_id:principal.value,capability:capability.value});await render();}));main.append(grant);
  main.append(card('Logical tenant ceilings',...admin.quotas.map(q=>{const value=input(q.approved);return box('row',el('strong',q.dimension),field('Approved '+q.dimension,value),
    el('span','Spent '+q.spent+' · held '+q.held),button('Update '+q.dimension,async()=>{await request(base+'/authority/control/tenant_quota',{dimension:q.dimension,expected_approved:q.approved,approved:value.value});await render();}));})));
  main.append(card('Financial windows & cross-window ceilings',paragraph('A window ID fixes its UTC dates. New windows require explicit authority; changing a limit retains existing spend and liabilities.'),
    ...admin.windows.filter(w=>w.dimension_key==='tenant'||w.dimension_key.startsWith('account:')).map(w=>{
      const limit=admin.limits.find(l=>l.dimension_key===w.dimension_key&&l.currency===w.currency)!;
      const approved=input(w.approved),ceiling=input(limit.liability_ceiling),window=input(w.window_id),start=input(w.starts_at),end=input(w.ends_at);
      return box('card',el('h3',w.dimension_key+' · '+w.currency),details([['Spent / held',w.spent+' / '+w.held],['Retained liability',limit.liability]]),
        box('grid',field('Window '+w.currency,window),field('Approved minor units '+w.currency,approved),field('Liability ceiling '+w.currency,ceiling),field('UTC starts',start),field('UTC ends',end)),
        button('Save financial window '+w.currency+' '+w.dimension_key,async()=>{await request(base+'/authority/finance',{expected_configuration_digest:admin.configuration_digest,
          limits:[{dimension_key:w.dimension_key,currency:w.currency,window_id:window.value,approved:approved.value,liability_ceiling:ceiling.value,starts_at:start.value,ends_at:end.value,timezone:'UTC',recurrence:'FIXED'}]},'AdminResponse');await render();}));})));
  main.append(card('Account controls',...admin.accounts.map(a=>box('row spread',el('span',a.canonical_account+' · '+(a.stopped?'Stopped':'Clear')+' · quarantine '+a.quarantined),
    a.stopped?button('Release account Stop '+a.canonical_account,async()=>{await request(base+'/authority/control/account_stop_release',{account:a.canonical_account,environment:a.environment,expected_revision:a.revision});await render();}):paragraph('Use a job’s recovery view to Stop the account.','small')))));
  await agentAdministration();
  main.append(card('Retention & release scope',paragraph('Payloads, authority audit, business identity tombstones and unresolved liabilities are separate retention classes. This evaluation keeps its records until the supervised disposable environment is archived. Cleanup never releases consumed identity or unresolved liability.'),
    paragraph('Supported: bounded reads (R), one primary call per effect (E), guided workflow authoring and synthetic recovery. Qualified mutation replay, autonomous rules (P), generated blocks (G), model authoring, supervised live money and production are disabled.')));
  main.append(card('Recent authority audit',paragraph('This export contains the current configuration and the bounded recent audit returned by the server. It is not a complete historical archive.'),
    button('Download current administration audit',()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(admin,null,2)],{type:'application/json'}));const link=el('a');link.href=url;link.download='steerarco-administration.json';link.click();URL.revokeObjectURL(url);}),
    table(['Time','Action','Actor','Request digest'],admin.audit.map(a=>[a.created_at,a.action,a.actor_id,a.request_digest]))));
}

async function agentAdministration() {
  const name=input('Evaluation agent'),type=choice(['http','codex','claude'].map(v=>({value:v,label:prettify(v)}))),origin=input('http://127.0.0.1:8900');
  const output=box('stack');
  main.append(card('Pair an agent',paragraph('Pairing establishes identity only. A human separately verifies the device fingerprint, grants case access, delegates each job and approves exact requests.'),
    field('Agent name',name),field('Agent client',type),field('Agent API origin',origin),button('Create pairing invitation',async()=>{
      const enrollment=await request<any>(base+'/enrollment',{name:name.value,agent_type:type.value,server_url:origin.value});
      const id=enrollment.enrollment_id;output.replaceChildren(details([['Enrollment',id],['Expires',enrollment.expires_at]]),code(enrollment.command),
        paragraph('Run the integrity-pinned pairing command in the agent environment, then compare its displayed fingerprint.','small'),button('Check device fingerprint',async()=>{
          const device=await request<any>(base+'/enrollment/'+id);const fingerprint=input('');
          output.append(details([['State',device.state],['Device fingerprint',device.device_fingerprint]]),field('Confirm fingerprint shown by the agent',fingerprint),
            button('Approve this device identity',async()=>{if(fingerprint.value!==device.device_fingerprint)throw Error('Fingerprint mismatch.');await request(base+'/enrollment/'+id+'/approve',
              {device_fingerprint:fingerprint.value,expected_revision:device.revision});message('Identity approved. Pairing still grants no case or job rights.');}));}));}),output));
  const agents=await request<any>(base+'/agents');main.append(card('Registered agents',...agents.agents.map((a:any)=>box('card',details([['Agent',a.name],['Principal',a.agent_id],['State',a.status],['Task authority',a.task_authorization],['External isolation',a.isolation]]),
    box('row',button('Suspend '+a.name,async()=>{await request(base+'/agents/'+a.agent_id+'/suspend',{expected_revision:a.revision});await render();},'danger'),
      button('Revoke '+a.name,async()=>{await request(base+'/agents/'+a.agent_id+'/revoke',{expected_revision:a.revision});await render();},'danger'))))));
}

async function start() {
  const selected=location.hash.slice(1);if(screens.some(([s])=>s===selected))screen=selected as Screen;
  try{session=await request<Session>('/authority/session',undefined,'Session');}catch{session=null;}
  await render();
}
start().catch(error=>{host.textContent='Application unavailable: '+text(error);});
