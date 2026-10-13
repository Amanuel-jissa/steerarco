import { extensionApi, extensionCommand, type Identity, type Service, type Connection, type Restrictions, type ConnectedAgent, type Enrollment, type ScopePolicy, type PolicyState, type PolicySuggestion, type BrowserAuthorization } from './api';

export type ManagementTab = 'services' | 'agents' | 'rules';
type Context = { identity: () => Identity | undefined; busy: () => boolean; action: (fn: () => Promise<void>) => Promise<void>; render: () => void; feedback: (message: string) => void; root: () => string; explain: (error: unknown) => string };
type Notice = { tab: ManagementTab; kind: 'ok' | 'error' | 'warning'; text: string };
const escape = (value: unknown): string => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]!));
const pretty = (value: unknown): string => JSON.stringify(value, null, 2);
const list = (value: string): string[] => [...new Set(value.split(/[\n,]/).map(item => item.trim()).filter(Boolean))];
const input = (id: string): string => (document.getElementById(id) as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement)?.value.trim() ?? '';
const selected = (name: string): string[] => [...document.querySelectorAll<HTMLInputElement>(`input[name="${name}"]:checked`)].map(item => item.value);
const policyLists = [ ['agents','Authorized agent IDs'], ['connections','Connection IDs'], ['packages','Package names'], ['actions','Allowed actions'], ['accounts','Account IDs'], ['repositories','Repositories (owner/name)'], ['calendars','Calendar IDs'], ['document_ids','Document IDs'], ['recipients','Exact recipients'], ['destinations','Data destinations'], ['required_approval','Actions requiring review'], ['prohibited_actions','Prohibited actions'] ] as const;
const dimensions = ['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'];
export const emptyPolicy = (): ScopePolicy => ({schema_version:'steerarco.scope_rules/1',name:'',agents:[],connections:[],packages:[],actions:[],accounts:[],repositories:[],calendars:[],document_ids:[],recipients:[],destinations:[],permissions:[],budgets:Object.fromEntries(dimensions.map(name => [name,'0'])),valid_from:null,valid_until:null,deadline:null,required_approval:[],prohibited_actions:[]});

/** Operator views consume existing governed server state. No view grants task authority. */
export class ManagementPanels {
  private services: Service[] = [];
  private connections: Connection[] = [];
  private agents: ConnectedAgent[] = [];
  private enrollment: Enrollment | null = null;
  private policy: PolicyState | null = null;
  private draft: ScopePolicy = emptyPolicy();
  private templates: {name: string; policy: ScopePolicy; revision?: string}[] = [];
  private preview: Record<string, unknown> | null = null;
  private service = '';
  private agentType = 'codex';
  private editing: Connection | null = null;
  private connectionDraft: Restrictions | null = null;
  private designatedTest = false;
  private server = location.origin;
  private notice: Notice | null = null;
  private quickAgent = '';
  private quickConnection = '';
  constructor(private context: Context) {}
  reset(): void { this.services=[];this.connections=[];this.agents=[];this.enrollment=null;this.policy=null;this.draft=emptyPolicy();this.templates=[];this.preview=null;this.editing=null;this.service='';this.agentType='codex';this.connectionDraft=null;this.designatedTest=false;this.notice=null;this.quickAgent='';this.quickConnection=''; }
  async load(tab: ManagementTab): Promise<void> {
    if (!this.context.identity()) return;
    if (tab === 'services') {
      const [catalog, records] = await Promise.all([extensionApi<{services:Service[]}>('/services'),extensionApi<{connections:Connection[]}>('/connections')]);
      this.services=catalog.services.filter(service=>service.implemented);this.connections=records.connections;
      if (!this.services.some(item=>item.id===this.service)) this.service=this.services[0]?.id ?? '';
      if(this.editing)this.editing=this.connections.find(item=>item.connection_id===this.editing?.connection_id) ?? null;
    } else if(tab === 'agents') {
      const result=await extensionApi<{agents:ConnectedAgent[]}>('/agents');this.agents=result.agents;
      if(this.enrollment){const record=await extensionApi<Enrollment>(`/enrollment/${this.enrollment.enrollment_id}`);this.enrollment={...this.enrollment,...record,command:['REDEEMED','EXPIRED'].includes(record.state)?undefined:this.enrollment.command ?? record.command};}
    } else {
      const [policy,templates]=await Promise.all([extensionApi<PolicyState>('/policies'),extensionApi<{templates:{name:string;policy:ScopePolicy;revision?:string}[]}>('/templates')]);
      const changed=policy.revision!==this.policy?.revision;this.policy=policy;this.templates=templates.templates;
      if(changed)this.draft=policy.policy ? structuredClone(policy.policy) : emptyPolicy();
      // Quick setup choices; a failed read only hides them.
      const [agents,connections]=await Promise.allSettled([extensionApi<{agents:ConnectedAgent[]}>('/agents'),extensionApi<{connections:Connection[]}>('/connections')]);
      if(agents.status==='fulfilled')this.agents=agents.value.agents;
      if(connections.status==='fulfilled')this.connections=connections.value.connections;
    }
  }
  private human(): boolean { return this.context.identity()?.kind.toUpperCase()==='HUMAN'; }
  private disabled(extra=false): string { return this.context.busy() || !this.human() || extra ? ' disabled' : ''; }
  private button(id:string,text:string,extra=false,style='secondary'):string{return `<button type="button" id="${id}" class="${style}"${this.disabled(extra)}>${text}</button>`;}
  /** Result of the last action on this tab, shown next to the controls that caused it. */
  private noticeFor(tab:ManagementTab):string{const notice=this.notice;return notice&&notice.tab===tab?`<p class="notice ${notice.kind==='ok'?'':notice.kind}" data-testid="panel-notice">${escape(notice.text)}</p>`:'';}
  render(tab: ManagementTab): string {
    if(!this.context.identity())return '<article class="card empty">Sign in to inspect tenant connections, agent registrations and policies.</article>';
    return tab==='services'?this.servicePanel():tab==='agents'?this.agentPanel():this.rulePanel();
  }
  private record(connection:Connection,index:number):string {
    const editing=this.editing?.connection_id===connection.connection_id;
    return `<section class="connection-record${editing?' editing':''}" data-testid="connection"${editing?' data-editing="true"':''}><h3>${escape(connection.account.display_name)} · ${escape(connection.service)}</h3><span class="badge">${escape(connection.state)}</span>${editing?' <span class="badge" data-testid="being-edited">Being edited</span>':''}<dl><dt>Connection / account</dt><dd class="digest">${escape(connection.connection_id)} / ${escape(connection.account.id)}</dd><dt>Provider grant revocation</dt><dd>${escape(connection.provider_revocation??'NOT_REQUESTED')}${connection.provider_revocation==='OPERATOR_REQUIRED'?' · <a href="https://github.com/settings/tokens" target="_blank" rel="noopener noreferrer">Revoke the test grant in GitHub settings</a>':''}</dd><dt>Owner / revision</dt><dd class="digest">${escape(connection.owner_id)} / <span data-testid="connection-revision">${escape(connection.revision)}</span></dd><dt>Provider scopes</dt><dd>${escape(connection.scopes.join(', '))}</dd><dt>Supported actions</dt><dd>${escape(connection.actions.join(', '))}</dd><dt>Allowed actions</dt><dd data-testid="allowed-actions">${escape(connection.restrictions.actions.join(', '))}</dd><dt>Health / qualification</dt><dd>${escape(typeof connection.health==='string'?connection.health:pretty(connection.health))} / ${escape(connection.qualification)}</dd></dl><details><summary>Enforced resource/action restrictions</summary><pre>${escape(pretty(connection.restrictions))}</pre></details><div class="actions">${this.button(`connection-edit-${index}`,'Configure / reconnect')}${this.button(`connection-refresh-${index}`,'Refresh health',connection.state!=='ACTIVE')}${this.button(`connection-revoke-${index}`,'Revoke',connection.state==='REVOKED','danger')}${this.button(`connection-disconnect-${index}`,'Disconnect',connection.state==='DISCONNECTED','danger')}</div></section>`;
  }
  private servicePanel(): string {
    const service=this.services.find(item=>item.id===this.service);
    const restrictions=this.connectionDraft??this.editing?.restrictions;
    const browser=service?.oauth_browser===true;
    const google=service?.id==='gmail'||service?.id==='google_calendar';
    const editing=this.editing;
    const credentials=`<label class="field">Provider access token<input id="connection-token" type="password" autocomplete="off" ${google||editing?'':'required'}${this.disabled()}></label><details><summary>Refresh credentials (optional)</summary><div class="stack"><label class="field">Refresh token<input id="connection-refresh-token" type="password" autocomplete="off"${this.disabled()}></label><label class="field">OAuth client ID<input id="connection-client-id" autocomplete="off"${this.disabled()}></label><label class="field">OAuth client secret<input id="connection-client-secret" type="password" autocomplete="off"${this.disabled()}></label></div></details>`;
    const duplicates=!editing&&service?this.connections.filter(item=>item.state==='ACTIVE'&&item.service===service.id):[];
    const grantedNote=(action:string):string=>editing&&editing.state==='ACTIVE'&&!editing.actions.includes(action)?' <span class="hint">(not granted by Google yet: tick it, then use Reconnect with Google)</span>':'';
    const indexed=this.connections.map((connection,index)=>[connection,index] as const);
    const active=indexed.filter(([connection])=>connection.state==='ACTIVE');
    const inactive=indexed.filter(([connection])=>connection.state!=='ACTIVE');
    return `<div class="grid"><article class="card wide"><h2>Connected Services</h2><p>Connections expose bounded tools to the governance kernel. Account access still requires a confirmed task, current restrictions, budgets and exact review.</p><p class="notice warning">Implemented adapters are awaiting live qualification. Use only explicitly designated test accounts and resources.</p></article>
    <article class="card"><h2>${editing?'Configure connection':'Connect a test service'}</h2>${editing?`<p class="notice" data-testid="editing-target">Editing ${escape(editing.account.id)} · ${escape(editing.service)} · connection <span class="digest">${escape(editing.connection_id)}</span> · revision ${escape(editing.revision)} · ${escape(editing.state)}</p>`:''}${duplicates.length?`<p class="notice warning" data-testid="duplicate-warning">You already have an active ${escape(service?.name)} connection (${escape(duplicates.map(item=>item.account.id).join(', '))}). To change what it may do, click Configure / reconnect on it instead of connecting again: a second connection to the same account adds nothing.</p>`:''}<form id="connection-form" class="stack"><label class="field">Service<select id="service-kind"${this.disabled(!!editing)}>${this.services.map(item=>`<option value="${escape(item.id)}" ${item.id===this.service?'selected':''}>${escape(item.name)}</option>`).join('')}</select></label>
    ${service?`<fieldset><legend>Allowed actions</legend>${service.actions.map(action=>`<label class="inline-check"><input type="checkbox" name="connection-actions" value="${escape(action)}" ${restrictions?.actions.includes(action)?'checked':''}${this.disabled()}>${escape(action)}${grantedNote(action)}</label>`).join('')}</fieldset>`:'<p>No implemented service adapter is available.</p>'}
    ${(['accounts','repositories','calendars','recipients'] as const).map(key=>`<label class="field">Designated ${key} (one per line)<textarea id="connection-${key}" rows="2"${this.disabled()}>${escape(restrictions?.resources[key]?.join('\n')??'')}</textarea></label>`).join('')}
    ${browser?'<p>Continue to Google to select the designated test account and consent to the access needed for the selected actions. Provider credentials stay on the server.</p>':google?'<p class="notice">Google browser consent needs one-time setup on the operator host. Follow <code>docs/GOOGLE_QUICKSTART.md</code> and restart the server, or use a protected provider token below.</p>':''}
    ${google?'':credentials}
    <label class="inline-check"><input id="designated-test" type="checkbox" required ${this.designatedTest?'checked':''}${this.disabled()}>I designate the entered account and resources for test execution.</label><div class="actions">${browser||!google?`<button type="submit" id="${browser?'connection-google-start':'connection-manual-submit'}"${this.disabled(!service)}>${browser?(editing?'Reconnect with Google':'Connect with Google'):(editing?'Reconnect with protected credentials':'Connect designated service')}</button>`:''}${editing?this.button('connection-restrict','Save restrictions')+this.button('connection-edit-cancel','Close editor'):''}</div>
    ${editing?'<p class="hint">Save restrictions changes what this connection allows without a new Google consent; the revision increases, so tasks proposed against the old revision must be proposed again. To allow an action Google has not granted, use Reconnect with Google.</p>':''}${this.noticeFor('services')}
    ${google?`<details><summary>Advanced: connect with a provider token</summary><p class="hint">Use a provider access token for a designated test account. Never enter your Google password.</p>${credentials}<button type="submit" id="connection-manual-submit" class="secondary"${this.disabled(!service)}>${editing?'Reconnect with protected credentials':'Connect with protected credentials'}</button></details>`:''}
    <p class="hint">Connection access remains bounded by these restrictions. Task confirmation and exact approval remain required. Protected credentials are cleared from this form and excluded from agent tools, commands and displayed state.</p></form>${service?.docs?.length?`<details><summary>Official provider documentation</summary>${service.docs.filter(url=>url.startsWith('https://')).map(url=>`<p><a href="${escape(url)}" target="_blank" rel="noopener noreferrer">${escape(url)}</a></p>`).join('')}</details>`:''}</article>
    <article class="card"><h2>Tenant connections</h2>${this.connections.length?'':'<p>No connection registered for this tenant.</p>'}${active.map(([connection,index])=>this.record(connection,index)).join('')}${this.connections.length&&!active.length?'<p>No active connection.</p>':''}${inactive.length?`<details><summary>Inactive connections (${inactive.length})</summary>${inactive.map(([connection,index])=>this.record(connection,index)).join('')}</details>`:''}<p class="hint">Google access renews automatically while a connection is active. Refresh health re-checks the grant and creates a new revision, so tasks proposed earlier must be proposed again. Revoke ends a connection permanently; Google access is removed when no other active Google connection still uses it. History and reconciliation remain preserved.</p></article></div>`;
  }
  private agentPanel():string {
    const enrollment=this.enrollment;
    return `<div class="grid"><article class="card wide"><h2>Connected Agents</h2><p>Use your existing agent account on its host. Steerarco collects no model provider API keys during pairing and creates a separate restricted identity for governed tools. Each task needs its own confirmed root authority. Codex CLI and Claude Code have setup options below; other clients must support the HTTP, SDK or MCP interface. The ChatGPT website is not connected by this pairing flow.</p></article><article class="card"><h2>One-command setup</h2><form id="enrollment-form" class="stack"><label class="field">Agent type<select id="agent-type"${this.disabled()}><option value="codex" ${this.agentType==='codex'?'selected':''}>Codex CLI</option><option value="claude" ${this.agentType==='claude'?'selected':''}>Claude Code</option><option value="http" ${this.agentType==='http'?'selected':''}>HTTP / SDK / MCP</option></select></label><section id="agent-own-account" data-testid="agent-own-account">${this.agentOwnAccount()}</section><h3>2. Pair with Steerarco</h3><label class="field">Agent name<input id="agent-name" maxlength="80" required${this.disabled()}></label><label class="field">Self-hosted server URL<input id="agent-server" type="url" value="${escape(this.server)}" required${this.disabled()}></label><button type="submit"${this.disabled()}>Create pairing command</button></form><p class="hint">Run the integrity-checked, versioned command in a terminal on the agent host. It picks Python 3.12 or newer automatically. Existing agent configuration is preserved; an earlier SteerArco entry whose files were deleted is replaced. If it reports that the agent is already paired, run the same command again with <code>--replace</code> added at the end. Installation does not enable shell auto-approval or confirm tasks.</p>${this.noticeFor('agents')}${enrollment?`<section class="pairing" data-testid="pairing"><h3>Pairing ${escape(enrollment.state)}</h3><dl><dt>Enrollment / expiry</dt><dd class="digest">${escape(enrollment.enrollment_id)} / ${escape(enrollment.expires_at)}</dd><dt>Artifact version / SHA-256</dt><dd class="digest">${escape(enrollment.artifact?.version)} / ${escape(enrollment.artifact?.sha256)}</dd></dl>${enrollment.command?`<label class="field">Single-use installation command<textarea id="enrollment-command" rows="4" readonly spellcheck="false">${escape(enrollment.command)}</textarea></label>${this.button('copy-enrollment','Copy command')}`:''}${enrollment.device_fingerprint?`<h3>Verify this device fingerprint on the agent host</h3><p class="digest" data-testid="device-fingerprint">${escape(enrollment.device_fingerprint)}</p>${this.button('approve-device','Approve this device',enrollment.state!=='WAITING_APPROVAL')}`:'<p>Waiting for the command to request a device pairing.</p>'}${this.button('refresh-pairing','Inspect pairing state')}<p class="hint">The claim is short-lived and single-use. Device approval binds this tenant to the displayed device; it grants no administrator authority.</p></section>`:''}</article>
    <article class="card"><h2>Agent health and authority</h2>${this.agents.length?this.agents.map((agent,index)=>`<section class="connection-record" data-testid="connected-agent"><h3>${escape(agent.name)} · ${escape(agent.agent_type)}</h3><div class="authority-grid"><div><span class="label">Registration</span><strong>${escape(agent.registration)}</strong></div><div><span class="label">Connection</span><strong>${escape(agent.connection)}</strong></div><div><span class="label">Task authorization</span><strong>${escape(agent.task_authorization)}</strong></div><div><span class="label">Verified isolation</span><strong>${escape(agent.isolation)}</strong></div></div><p class="hint">Last seen ${escape(agent.last_seen_at??'never')} · revision ${escape(agent.revision)}</p><div class="actions">${this.button(`agent-suspend-${index}`,'Suspend',agent.status!=='ACTIVE','danger')}${this.button(`agent-reconnect-${index}`,'Reconnect')}${this.button(`agent-revoke-${index}`,'Revoke agent',agent.status==='REVOKED','danger')}</div></section>`).join(''):'<p>No registered agents for this tenant.</p>'}<p class="notice warning">External agent process, filesystem, network, model and output isolation remains unverified until independently established on its host. A skill or MCP installation alone proves no enforcement.</p></article></div>`;
  }
  private agentOwnAccount():string {
    if(this.agentType==='codex')return '<h3>1. Use your own Codex login</h3><p>Sign in on the agent host with your existing ChatGPT account, then create and run the pairing command below.</p><pre>codex login</pre><p><a href="https://developers.openai.com/codex/cli/reference/#codex-login" target="_blank" rel="noopener noreferrer">Official Codex login instructions</a></p>';
    if(this.agentType==='claude')return '<h3>1. Use your own Claude Code login</h3><p>Sign in on the agent host with your existing Claude account, then create and run the pairing command below.</p><pre>claude auth login</pre><p><a href="https://code.claude.com/docs/en/cli-reference" target="_blank" rel="noopener noreferrer">Official Claude Code login instructions</a></p>';
    return '<h3>1. Use your existing client</h3><p>Configure model access in your own HTTP, SDK or MCP client. Create and run the pairing command on that client’s host, then use the governed Steerarco interface. Compatibility depends on the client supporting this interface.</p>';
  }
  private quickFill():string {
    const agents=this.agents.filter(agent=>agent.status==='ACTIVE');
    const connections=this.connections.filter(connection=>connection.state==='ACTIVE'&&['gmail','google_calendar'].includes(connection.service));
    if(!this.quickAgent||!agents.some(agent=>agent.agent_id===this.quickAgent))this.quickAgent=agents[0]?.agent_id??'';
    if(!this.quickConnection||!connections.some(connection=>connection.connection_id===this.quickConnection))this.quickConnection=connections[0]?.connection_id??'';
    const ready=agents.length>0&&connections.length>0;
    return `<article class="card wide" data-testid="rules-quick-fill"><h2>Quick setup</h2><p>Fill the rules for one paired agent and one connection from that connection's own restrictions. Review the result in the editor below, then click <strong>Save policy revision</strong>. Nothing changes until you save.</p>
    ${ready?`<div class="form-grid"><label class="field">Agent<select id="quick-agent"${this.disabled()}>${agents.map(agent=>`<option value="${escape(agent.agent_id)}" ${agent.agent_id===this.quickAgent?'selected':''}>${escape(agent.name)} · ${escape(agent.agent_type)}</option>`).join('')}</select></label><label class="field">Connection<select id="quick-connection"${this.disabled()}>${connections.map(connection=>`<option value="${escape(connection.connection_id)}" ${connection.connection_id===this.quickConnection?'selected':''}>${escape(connection.service)} · ${escape(connection.account.id)} · ${escape(connection.restrictions.actions.join(', '))}</option>`).join('')}</select></label></div><div class="actions">${this.button('quick-fill','Fill from agent and connection',false,'')}</div>`:`<p class="notice warning">Pair an agent in Connected Agents and connect a Google service in Connected Services first.</p>`}
    ${this.policy?.policy?`<p class="hint">Saving replaces the current rules (revision ${escape(this.policy.revision)}). Tasks accepted under the current rules then stop and must be proposed again.</p>`:''}${this.noticeFor('rules')}</article>`;
  }
  private rulePanel():string {
    const draft=this.draft;
    return `<div class="grid">${this.quickFill()}<article class="card wide"><h2>Scope &amp; Rules</h2><p>Versioned tenant policy is checked with operator authority, package constraints, connection restrictions, agent authorization and confirmed task scope. Hard denial wins; review applies to permissible actions. Allowances never bypass exact approvals or root budgets.</p><dl><dt>Current revision / digest</dt><dd class="digest" data-testid="policy-revision">${escape(this.policy?.revision??'not loaded')} / ${escape(this.policy?.digest??'no policy')}</dd></dl><p class="hint">Empty allowlists grant no authority for that dimension. Natural-language names are descriptions. Policy edits cannot broaden a confirmed task.</p></article>
    <article class="card"><h2>Structured policy editor</h2><form id="policy-form" class="stack"><label class="field">Policy name<input id="policy-name" value="${escape(draft.name)}" maxlength="120" required${this.disabled()}></label><label class="field">Reusable task template<select id="policy-template"${this.disabled()}><option value="">Choose a saved policy</option>${this.templates.map((template,index)=>`<option value="${index}">${escape(template.name)}</option>`).join('')}</select></label>
    ${policyLists.map(([key,label])=>`<label class="field">${label} (one per line)<textarea id="policy-${key}" rows="2"${this.disabled()}>${escape(draft[key].join('\n'))}</textarea></label>`).join('')}<fieldset><legend>Permissions</legend>${['read','write','send'].map(permission=>`<label class="inline-check"><input type="checkbox" name="policy-permissions" value="${permission}" ${draft.permissions.includes(permission)?'checked':''}${this.disabled()}>${permission}</label>`).join('')}</fieldset><fieldset><legend>Budget ceilings</legend><div class="form-grid">${dimensions.map(dimension=>`<label class="field">${dimension}<input id="policy-budget-${dimension}" inputmode="numeric" pattern="0|[1-9][0-9]{0,18}" value="${escape(draft.budgets[dimension]??'0')}" required${this.disabled()}></label>`).join('')}</div></fieldset>${(['valid_from','valid_until','deadline'] as const).map(key=>`<label class="field">${key} (UTC ISO 8601; blank means no extra limit)<input id="policy-${key}" value="${escape(draft[key]??'')}"${this.disabled()}></label>`).join('')}
    <div class="actions"><button type="submit"${this.disabled()}>Save policy revision</button>${this.button('save-template','Save reusable template')}</div></form><details><summary>Current enforceable policy</summary><pre>${escape(pretty(this.policy?.policy))}</pre></details></article>
    <article class="card"><h2>Side-effect-free proposal preview</h2><form id="preview-form" class="stack"><label class="field">Action<input id="preview-action" required></label><label class="field">Permission<select id="preview-permission"><option value="read">read</option><option value="write">write</option><option value="send">send</option></select></label>${(['agent_id','connection_id','package','account','repository','calendar'] as const).map(key=>`<label class="field">${key}<input id="preview-${key}"></label>`).join('')}${(['document_ids','recipients','destinations'] as const).map(key=>`<label class="field">${key} (one per line)<textarea id="preview-${key}" rows="2"></textarea></label>`).join('')}<label class="field">Deadline (UTC ISO 8601)<input id="preview-deadline"></label><fieldset><legend>Proposed costs</legend><div class="form-grid">${dimensions.map(dimension=>`<label class="field">${dimension}<input id="preview-cost-${dimension}" inputmode="numeric" pattern="0|[1-9][0-9]{0,18}" value="0"></label>`).join('')}</div></fieldset><label class="inline-check"><input id="preview-root" type="checkbox" ${this.context.root()?'checked':'disabled'}>Include the selected confirmed root</label><button type="submit"${this.context.busy()?' disabled':''}>Preview proposal</button></form>${this.preview?`<div class="notice ${this.preview.decision==='DENIED'?'error':this.preview.decision==='REVIEW_REQUIRED'?'warning':''}" data-testid="policy-preview"><strong>${escape(this.preview.decision)}</strong><p>${escape((this.preview.reason_codes as string[]??[]).join(', '))}</p><p>Preview only — authorization: false.</p></div><details><summary>Preview explanation and revision</summary><pre>${escape(pretty(this.preview))}</pre></details>`:''}<p class="hint">Preview evaluates the current saved policy revision. It makes no provider calls, reserves no budget and creates no approval. Dispatch always rechecks current revisions.</p></article></div>`;
  }
  private restrictions():Restrictions{return {actions:selected('connection-actions'),resources:{accounts:list(input('connection-accounts')),repositories:list(input('connection-repositories')),calendars:list(input('connection-calendars')),recipients:list(input('connection-recipients'))}};}
  private readPolicy():ScopePolicy {
    const draft=emptyPolicy();draft.name=input('policy-name');
    for(const [key] of policyLists)draft[key]=list(input(`policy-${key}`));
    draft.permissions=selected('policy-permissions');
    for(const dimension of dimensions)draft.budgets[dimension]=input(`policy-budget-${dimension}`);
    for(const key of ['valid_from','valid_until','deadline'] as const)draft[key]=input(`policy-${key}`)||null;
    return draft;
  }
  bind(tab:ManagementTab):void {
    const click=(id:string,fn:()=>void)=>document.getElementById(id)?.addEventListener('click',fn);
    // Each action's result is also shown beside the controls that caused it.
    const act=(fn:()=>Promise<void>)=>void this.context.action(async()=>{this.notice=null;try{await fn();}catch(ex){this.notice={tab,kind:'error',text:this.context.explain(ex)};throw ex;}});
    const done=(kind:Notice['kind'],text:string)=>{this.notice={tab,kind,text};};
    if(tab==='services') {
      document.getElementById('service-kind')?.addEventListener('change',()=>{this.service=input('service-kind');this.connectionDraft=null;this.designatedTest=false;this.context.render();});
      document.getElementById('connection-form')?.addEventListener('submit',event=>{
        event.preventDefault();
        const editing=this.editing;
        const restrictions=this.restrictions();
        const designated_test=(document.getElementById('designated-test') as HTMLInputElement).checked;
        this.connectionDraft=restrictions;this.designatedTest=designated_test;
        if((event as SubmitEvent).submitter?.id==='connection-google-start'){
          const payload:Record<string,unknown>={service:this.service,restrictions,designated_test};
          if(editing){payload.connection_id=editing.connection_id;payload.expected_revision=editing.revision;}
          act(async()=>{
            if(!designated_test)throw Error('Designate the account and resources for test execution before continuing to Google.');
            if(!restrictions.actions.length)throw Error('Choose at least one allowed action before continuing to Google.');
            if(this.service==='google_calendar'&&!restrictions.resources.calendars.length)throw Error('Enter a designated test calendar before continuing to Google.');
            if(this.service==='gmail'&&restrictions.actions.some(action=>['gmail.drafts.create','gmail.messages.send'].includes(action))&&!restrictions.resources.recipients.length)throw Error('Enter designated test recipients before continuing to Google.');
            const result=await extensionCommand<BrowserAuthorization>('/connections/google/start',payload);location.assign(result.authorization_url);
          });
          return;
        }
        const credential:Record<string,string>={access_token:input('connection-token')};
        for(const [name,id] of [['refresh_token','connection-refresh-token'],['client_id','connection-client-id'],['client_secret','connection-client-secret']]){const value=input(id);if(value)credential[name]=value;}
        const payload={service:this.service,credential,restrictions,designated_test};
        act(async()=>{if(!credential.access_token)throw Error('Enter a provider access token to use protected credential setup.');await extensionCommand(editing?`/connections/${editing.connection_id}/reconnect`:'/connections',editing?{expected_revision:editing.revision,credential:payload.credential,designated_test:payload.designated_test,restrictions:payload.restrictions}:payload);this.editing=null;this.connectionDraft=null;this.designatedTest=false;await this.load('services');this.context.feedback('Connection registered. Task confirmation and exact approval remain required.');});
      });
      click('connection-restrict',()=>{const restrictions=this.restrictions();this.connectionDraft=restrictions;const editing=this.editing!;act(async()=>{
        const result=await extensionCommand<Connection>(`/connections/${editing.connection_id}/restrict`,{expected_revision:editing.revision,restrictions});
        this.connectionDraft=null;await this.load('services');
        done('ok',`Saved for ${editing.account.id}: revision ${editing.revision} → ${result.revision}. Allowed actions: ${result.restrictions.actions.join(', ')}. Tasks proposed against revision ${editing.revision} must be proposed again.`);
        this.context.feedback('Connection restrictions saved; current restrictions apply before dispatch.');});});
      click('connection-edit-cancel',()=>{this.editing=null;this.connectionDraft=null;this.designatedTest=false;this.notice=null;this.context.render();});
      this.connections.forEach((connection,index)=>{
        click(`connection-edit-${index}`,()=>{this.editing=connection;this.service=connection.service;this.connectionDraft=null;this.designatedTest=false;this.notice=null;this.context.render();document.getElementById('connection-form')?.scrollIntoView({block:'start'});});
        for(const verb of ['refresh','revoke','disconnect'])click(`connection-${verb}-${index}`,()=>act(async()=>{
          const result=await extensionCommand<Connection>(`/connections/${connection.connection_id}/${verb}`,{expected_revision:connection.revision});await this.load('services');
          done(verb==='refresh'?'ok':'warning',`${verb==='refresh'?'Health refreshed':verb==='revoke'?'Revoked':'Disconnected'} for ${connection.account.id}: revision ${connection.revision} → ${result.revision}.${verb==='refresh'?' Tasks proposed against the old revision must be proposed again.':' This connection can no longer be used for new work.'}`);
          this.context.feedback(`Connection ${verb} recorded. History and reconciliation remain available.`);}));
      });
    }else if(tab==='agents') {
      document.getElementById('agent-type')?.addEventListener('change',()=>{this.agentType=input('agent-type');const guidance=document.getElementById('agent-own-account');if(guidance)guidance.innerHTML=this.agentOwnAccount();});
      document.getElementById('enrollment-form')?.addEventListener('submit',event=>{event.preventDefault();const payload={name:input('agent-name'),agent_type:input('agent-type'),server_url:input('agent-server')};this.server=payload.server_url;act(async()=>{this.enrollment=await extensionCommand<Enrollment>('/enrollment',payload);this.context.feedback('Single-use pairing command created. Verify the device fingerprint before approval.');});});
      click('copy-enrollment',()=>act(async()=>{if(!this.enrollment?.command)throw Error('ENROLLMENT_COMMAND_UNAVAILABLE');await navigator.clipboard.writeText(this.enrollment.command);this.context.feedback('Pairing command copied. It expires and can be redeemed only once.');}));
      click('refresh-pairing',()=>act(async()=>{await this.load('agents');this.context.feedback('Pairing state inspected.');}));
      click('approve-device',()=>{const enrollment=this.enrollment!;act(async()=>{this.enrollment={...enrollment,...await extensionCommand<Enrollment>(`/enrollment/${enrollment.enrollment_id}/approve`,{device_fingerprint:enrollment.device_fingerprint,expected_revision:enrollment.revision??'1'})};await this.load('agents');done('ok','Approved. The terminal finishes within a few seconds and prints REGISTERED. Then restart your agent and open Scope & Rules to fill the rules.');this.context.feedback('Displayed device approved. Complete redemption on the agent host.');});});
      this.agents.forEach((agent,index)=>{
        for(const verb of ['suspend','revoke'])click(`agent-${verb}-${index}`,()=>act(async()=>{await extensionCommand(`/agents/${agent.agent_id}/${verb}`,{expected_revision:agent.revision});await this.load('agents');this.context.feedback(`Agent ${verb} recorded. Confirmed roots and their accounting are retained.`);}));
        click(`agent-reconnect-${index}`,()=>{const server=input('agent-server')||this.server;this.server=server;act(async()=>{this.enrollment=await extensionCommand<Enrollment>(`/agents/${agent.agent_id}/reconnect`,{expected_revision:agent.revision,server_url:server});this.context.feedback('Fresh pairing command created for the existing agent identity.');});});
      });
    }else {
      document.getElementById('policy-template')?.addEventListener('change',()=>{const value=input('policy-template');if(value!==''){this.draft=structuredClone(this.templates[Number(value)].policy);this.context.render();}});
      document.getElementById('policy-form')?.addEventListener('submit',event=>{event.preventDefault();this.draft=this.readPolicy();const payload={expected_revision:this.policy?.revision??'1',policy:this.draft};act(async()=>{await extensionCommand('/policies',payload);await this.load('rules');this.preview=null;done('ok',`Saved as revision ${this.policy?.revision}. Your agent can now propose tasks within these rules.`);this.context.feedback('New policy revision saved. Active task authority was not broadened.');});});
      document.getElementById('quick-agent')?.addEventListener('change',()=>{this.quickAgent=input('quick-agent');});
      document.getElementById('quick-connection')?.addEventListener('change',()=>{this.quickConnection=input('quick-connection');});
      click('quick-fill',()=>{const agent=input('quick-agent'),connection=input('quick-connection');act(async()=>{
        const suggestion=await extensionApi<PolicySuggestion>(`/policies/suggestion/${agent}/${connection}`);
        this.draft=suggestion.policy;this.preview=null;
        done('ok',`Filled from the agent and connection. Review the rules below, then click Save policy revision.${suggestion.replaces_existing?` Saving replaces the current rules (revision ${suggestion.replaces_revision}).`:''}`);});});
      click('save-template',()=>{this.draft=this.readPolicy();const payload={name:this.draft.name,expected_revision:this.templates.find(template=>template.name===this.draft.name)?.revision??'0',policy:this.draft};act(async()=>{await extensionCommand('/templates',payload);await this.load('rules');this.context.feedback('Reusable structured policy saved. Applying it still requires a policy revision.');});});
      document.getElementById('preview-form')?.addEventListener('submit',event=>{
        event.preventDefault();this.draft=this.readPolicy();const proposal:Record<string,unknown>={action:input('preview-action'),permission:input('preview-permission'),costs:Object.fromEntries(dimensions.map(dimension=>[dimension,input(`preview-cost-${dimension}`)]))};
        for(const key of ['agent_id','connection_id','package','account','repository','calendar','deadline']){const value=input(`preview-${key}`);if(value)proposal[key]=value;}
        for(const key of ['document_ids','recipients','destinations']){const value=list(input(`preview-${key}`));if(value.length)proposal[key]=value;}
        const payload:Record<string,unknown>={proposal};if((document.getElementById('preview-root') as HTMLInputElement).checked)payload.root_id=this.context.root();
        act(async()=>{this.preview=await extensionCommand('/policies/preview',payload);this.context.feedback('Preview computed without execution or authorization.');});
      });
    }
  }
}
