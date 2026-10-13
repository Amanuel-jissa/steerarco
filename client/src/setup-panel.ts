import { extensionApi, extensionCommand, type Connection, type ConnectedAgent, type PolicyState, type ProposalSummary } from './api';

/**
 * Live-mode start page: a setup checklist driven by authoritative server state,
 * copyable agent prompts and the proposals waiting for the operator. Every
 * button calls an existing governed route; nothing here grants task authority.
 */
type Tab = 'services' | 'agents' | 'rules';
type Context = {
  busy: () => boolean;
  human: () => boolean;
  action: (fn: () => Promise<void>) => Promise<void>;
  feedback: (message: string) => void;
  installed: () => Record<string, unknown>[];
  reloadPackages: () => Promise<void>;
  openTab: (tab: Tab) => void;
  openTask: (root: string) => Promise<void>;
  inspectProposal: (id: string) => Promise<void>;
};
const escape = (value: unknown): string => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]!));
const SERVICES = ['gmail', 'google_calendar'];
const PACKAGE = 'service_workflow';

export function agentPrompt(kind: 'draft' | 'send', recipient: string): string {
  const action = kind === 'draft'
    ? `creates a Gmail draft (action gmail.drafts.create) to ${recipient} with the subject "SteerArco test draft"`
    : `sends one email (action gmail.messages.send) to ${recipient} with the subject "SteerArco test send"`;
  return [
    'Use only the steerarco tools; do not run shell commands.',
    `Call steerarco_context, then propose one task that ${action} and a three-line plain-text body saying you wrote it through SteerArco.`,
    'Copy the envelope_template exactly and only add payload.intents. Leave idempotency_key out.',
    'Then tell me the proposal ID and stop. Nothing runs until I accept and approve it in the SteerArco dashboard.',
    'If a tool refuses, tell me the code instead of trying variations.',
  ].join(' ');
}

export const followUpPrompt = (): string => [
  'Use only the steerarco tools. Call steerarco_proposal with that proposal ID until it shows a root_id.',
  'Then call steerarco_submit_action with that root_id, action service_workflow.prepare and arguments {}, and tell me the result.',
  'When I say it is approved, call steerarco_submit_action with action service_workflow.dispatch and arguments {}, then report the final status.',
].join(' ');

export class SetupGuide {
  connections: Connection[] = [];
  agents: ConnectedAgent[] = [];
  policy: PolicyState | null = null;
  proposals: ProposalSummary[] = [];
  private loaded = false;
  constructor(private context: Context) {}

  reset(): void { this.connections = []; this.agents = []; this.policy = null; this.proposals = []; this.loaded = false; this.problem = ''; }

  /** Never blocks sign-in: a failed read is shown in the checklist instead. */
  async load(): Promise<void> {
    const [connections, agents, policy, proposals] = await Promise.allSettled([
      extensionApi<{connections: Connection[]}>('/connections'),
      extensionApi<{agents: ConnectedAgent[]}>('/agents'),
      extensionApi<PolicyState>('/policies'),
      extensionApi<{proposals: ProposalSummary[]}>('/agent/proposals'),
    ]);
    const problems: string[] = [];
    const value = <T,>(result: PromiseSettledResult<T>): T | null => {
      if (result.status === 'fulfilled') return result.value;
      const reason = result.reason instanceof Error ? result.reason.message : String(result.reason);
      if (reason === 'UNAUTHENTICATED') throw result.reason;
      problems.push(reason);
      return null;
    };
    this.connections = value(connections)?.connections ?? [];
    this.agents = value(agents)?.agents ?? [];
    this.policy = value(policy);
    this.proposals = value(proposals)?.proposals ?? [];
    this.problem = [...new Set(problems)].join(', ');
    this.loaded = true;
  }
  private problem = '';

  private packageInstalled(): boolean {
    return this.context.installed().some(item => {
      const manifest = (item.manifest ?? {}) as Record<string, unknown>;
      return (item.name ?? manifest.name) === PACKAGE && item.enabled !== false;
    });
  }
  private activeConnections(): Connection[] { return this.connections.filter(item => item.state === 'ACTIVE' && SERVICES.includes(item.service)); }
  private activeAgents(): ConnectedAgent[] { return this.agents.filter(item => item.status === 'ACTIVE'); }
  private rulesReady(): boolean {
    const rules = this.policy?.policy;
    if (!rules) return false;
    return rules.packages.includes(PACKAGE) && this.activeAgents().some(agent => rules.agents.includes(agent.agent_id))
      && this.activeConnections().some(connection => rules.connections.includes(connection.connection_id));
  }
  recipient(): string {
    const rules = this.policy?.policy;
    const connection = this.activeConnections().find(item => item.service === 'gmail' && (!rules || rules.connections.includes(item.connection_id)));
    return rules?.recipients[0] ?? connection?.restrictions.resources.recipients[0] ?? 'your own Gmail address';
  }
  private canSend(): boolean { return !!this.policy?.policy?.actions.includes('gmail.messages.send') && !!this.policy?.policy?.permissions.includes('send'); }

  render(): string {
    if (!this.loaded) return '<article class="card wide"><h2>Get started</h2><p>Loading setup state…</p></article>';
    const button = (id: string, text: string, style = 'secondary', disabled = false): string =>
      `<button type="button" id="${id}" class="${style}"${this.context.busy() || !this.context.human() || disabled ? ' disabled' : ''}>${text}</button>`;
    const steps: [boolean, string, string, string][] = [
      [this.packageInstalled(), 'Install the email and calendar package', 'Adds the reviewed Gmail/Calendar workflow. Installing grants no authority by itself.', button('setup-install', 'Install', '')],
      [this.activeConnections().length > 0, 'Connect Gmail', 'Choose the actions (create drafts, send) and your own address as the only recipient, then continue to Google.', button('setup-open-services', 'Open Connected Services')],
      [this.activeAgents().length > 0, 'Pair your agent', 'Create a pairing command, run it in a terminal and approve the fingerprint.', button('setup-open-agents', 'Open Connected Agents')],
      [this.rulesReady(), 'Set the rules', 'Fill the rules from your agent and connection in one click, review them and save.', button('setup-open-rules', 'Open Scope & Rules')],
    ];
    const ready = steps.every(step => step[0]);
    const prompts = ready ? `<div class="stack" data-testid="agent-prompts"><p>Start your agent (for Codex: run <code>codex</code> in an empty folder) and paste one prompt:</p>
      <div class="actions">${button('copy-draft-prompt', 'Copy draft prompt')}${this.canSend() ? button('copy-send-prompt', 'Copy send prompt') : ''}${button('copy-follow-up-prompt', 'Copy follow-up prompt')}</div>
      <details><summary>Show the prompts</summary><pre data-testid="draft-prompt">${escape(agentPrompt('draft', this.recipient()))}</pre>${this.canSend() ? `<pre>${escape(agentPrompt('send', this.recipient()))}</pre>` : ''}<pre>${escape(followUpPrompt())}</pre></details>
      <p class="hint">The follow-up prompt lets your agent prepare and run the task after you accept it. You can instead do both here with the task's buttons.</p></div>` : '';
    return `<article class="card wide" data-testid="setup-checklist"><h2>${ready ? 'Ready: ask your agent' : 'Get started'}</h2>${this.problem ? `<p class="notice warning">Some setup state could not be read (${escape(this.problem)}). Click Refresh state.</p>` : ''}
      <ol class="checklist">${steps.map(([done, title, hint, action], index) => `<li class="step${done ? ' done' : ''}" data-testid="setup-step"><span class="step-index">${done ? '✓' : index + 1}</span><div class="step-text"><strong>${title}</strong>${done ? '' : `<p class="hint">${hint}</p>`}</div>${done ? '<span class="badge">Done</span>' : action}</li>`).join('')}</ol>
      ${prompts}</article>${this.proposalList()}`;
  }

  private proposalList(): string {
    const waiting = this.proposals.filter(item => item.state === 'WAITING_REVIEW');
    const accepted = this.proposals.filter(item => item.state === 'BOUND' && item.root_id).slice(0, 5);
    const disabled = this.context.busy() || !this.context.human() ? ' disabled' : '';
    const row = (item: ProposalSummary, index: number): string => `<section class="connection-record" data-testid="proposal-row">
      <h3>${escape(item.proposer_name ?? 'Agent')} proposes ${escape(item.actions.join(', ') || 'a task')}</h3>
      <dl><dt>To</dt><dd>${escape(item.recipients.join(', ') || '—')}</dd><dt>Subject</dt><dd>${escape(item.subjects.join(' / ') || '—')}</dd><dt>Proposed</dt><dd>${escape(item.created_at ?? '')}</dd></dl>
      <button type="button" id="proposal-review-${index}"${disabled}>Review proposal</button></section>`;
    return `<article class="card wide" data-testid="agent-proposals"><h2>Proposals waiting for you</h2>
      ${waiting.length ? waiting.map(row).join('') : '<p class="hint">No proposal is waiting. After your agent proposes a task, click Refresh state.</p>'}
      ${accepted.length ? `<details><summary>Recently accepted (${accepted.length})</summary>${accepted.map((item, index) => `<div class="actions"><span>${escape(item.actions.join(', '))} · ${escape(item.subjects.join(' / '))}</span><button type="button" class="secondary" id="proposal-open-${index}"${disabled}>Open task</button></div>`).join('')}</details>` : ''}</article>`;
  }

  bind(): void {
    const click = (id: string, fn: () => void): void => document.getElementById(id)?.addEventListener('click', fn);
    const copy = (text: string, message: string): void => void this.context.action(async () => { await navigator.clipboard.writeText(text); this.context.feedback(message); });
    click('setup-install', () => void this.context.action(async () => {
      const available = await extensionApi<{packages: {name: string; version: string; digest: string}[]}>('/agent/packages/available');
      const item = available.packages.find(value => value.name === PACKAGE);
      if (!item) throw Error('UNREGISTERED_DOMAIN_PACKAGE');
      await extensionCommand('/agent/packages/install', {name: item.name, version: item.version, digest: item.digest});
      await this.context.reloadPackages();
      this.context.feedback('Package installed. It grants no authority until a task is accepted and approved.');
    }));
    click('setup-open-services', () => this.context.openTab('services'));
    click('setup-open-agents', () => this.context.openTab('agents'));
    click('setup-open-rules', () => this.context.openTab('rules'));
    click('copy-draft-prompt', () => copy(agentPrompt('draft', this.recipient()), 'Draft prompt copied. Paste it into your agent.'));
    click('copy-send-prompt', () => copy(agentPrompt('send', this.recipient()), 'Send prompt copied. Paste it into your agent.'));
    click('copy-follow-up-prompt', () => copy(followUpPrompt(), 'Follow-up prompt copied.'));
    this.proposals.filter(item => item.state === 'WAITING_REVIEW').forEach((item, index) =>
      click(`proposal-review-${index}`, () => void this.context.action(() => this.context.inspectProposal(item.proposal_id))));
    this.proposals.filter(item => item.state === 'BOUND' && item.root_id).slice(0, 5).forEach((item, index) =>
      click(`proposal-open-${index}`, () => void this.context.action(() => this.context.openTask(item.root_id!))));
  }
}
