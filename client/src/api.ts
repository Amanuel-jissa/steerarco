import { strictParse, validateRecord, type UInt } from './contracts';

export interface Identity { name: string; token: string; tenant_id: string; principal_id: string; kind: string }
export interface Invoice { client_id: string; client_name: string; contact_id: string; mailbox: string; invoice_number: string; currency: string; total_amount_minor: UInt; invoice_version_id: string; document_id: string }
export interface LedgerRow { scope_id: string; dimension: string; approved: UInt; spent: UInt; held: UInt }
export type { RunState, CommandResult } from './contracts';
import type { CommandResult } from './contracts';
export type { ReviewView as Review } from './contracts';
export interface ReviewContent { sender: string; to: string[]; cc: string[]; bcc: string[]; subject: string; body: string; html?: string | null; attachment: { filename: string; base64: string; sha256: string; byte_length: UInt; version_id: string }; request_base64: string; request_digest: string }
export interface Operation { operation_id: string; state: string; approval_id?: string | null; binding_digest?: string; [key: string]: unknown }
export interface LocalTask { root_id: string; revision: UInt; contract: Record<string, unknown>; draft_digest: string; confirmation_challenge: string; plan_digest?: string | null; review_id?: string | null; operations: Operation[]; budgets: unknown; events: Record<string, unknown>[]; recovery: Record<string, unknown>[]; documents: Record<string, unknown>[]; [key: string]: unknown }


let token = '';
let csrf = '';
export function setSession(value: string): void { csrf = value; token = ''; }
export function setIdentity(value: string): void { token = value; }
export async function api<T>(path: string, init: RequestInit = {}, kernelRecord = true): Promise<T> {
  const response = await fetch(`/v1${path}`, { ...init, credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf, 'Accept': 'application/json', ...(token ? { 'Authorization': `Bearer ${token}` } : {}), ...init.headers }, cache: 'no-store' });
  const raw = await response.text();
  const value = strictParse(raw) as Record<string, unknown>;
  if (!response.ok) {
    const error = new Error(String(value.reason_code ?? value.code ?? value.detail ?? `Request failed (${response.status})`)) as Error & { detail?: string };
    // Rule refusals carry a fixed list of reasons after ': ' in message.
    if (typeof value.message === 'string' && value.message.includes(': ')) error.detail = value.message.split(': ').slice(1).join(': ');
    throw error;
  }
  if (kernelRecord && typeof value.schema_version === 'string') validateRecord(value);
  return value as T;
}
/** Additive management/read projections are strict JSON, not kernel authority records. */
export function extensionApi<T>(path: string, init: RequestInit = {}): Promise<T> { return api<T>(path, init, false); }
export function extensionCommand<T>(path: string, payload: Record<string, unknown>): Promise<T> {
  return extensionApi<T>(path, {method: 'POST', headers: {'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID()}, body: JSON.stringify(payload)});
}
export interface AuthOptions { google: boolean; mode: string }
export interface BrowserAuthorization { authorization_url: string }
export interface Service { id: string; name: string; actions: string[]; implemented: boolean; live_qualified: boolean; credential_entry: string; oauth_browser: boolean; docs: string[] }
export interface Restrictions { actions: string[]; resources: { repositories: string[]; calendars: string[]; recipients: string[]; accounts: string[] } }
export interface Connection { connection_id: string; service: string; owner_id: string; revision: string; state: string; account: {id: string; display_name: string}; scopes: string[]; actions: string[]; restrictions: Restrictions; health: unknown; qualification: string; updated_at: string; provider_revocation?: string }
export interface ConnectedAgent { agent_id: string; name: string; agent_type: string; status: string; revision: string; owner_id: string; last_seen_at: string | null; registration: string; connection: string; task_authorization: string; isolation: string }
export interface Enrollment { enrollment_id: string; revision?: string; expires_at: string; command?: string; artifact?: {version: string; integrity: string; sha256: string}; state: string; device_fingerprint?: string | null }
export interface ScopePolicy { schema_version: 'steerarco.scope_rules/1'; name: string; agents: string[]; connections: string[]; packages: string[]; actions: string[]; accounts: string[]; repositories: string[]; calendars: string[]; document_ids: string[]; recipients: string[]; destinations: string[]; permissions: string[]; budgets: Record<string,string>; valid_from: string | null; valid_until: string | null; deadline: string | null; required_approval: string[]; prohibited_actions: string[] }
export interface PolicyState { policy: ScopePolicy | null; revision: string; digest: string | null; server_time?: string }
export interface PolicySuggestion { policy: ScopePolicy; replaces_revision: string; replaces_existing: boolean }
export interface ProposalSummary { proposal_id: string; state: string; root_id: string | null; created_at: string | null; envelope_digest: string | null; proposer_id: string | null; proposer_name: string | null; package: string | null; service: string | null; connection_id: string | null; connection_revision: string | null; actions: string[]; recipients: string[]; subjects: string[] }
export function command(path: string, parameters: Record<string, unknown>, revision: UInt = '1' as UInt, binding: string | null = null, challenge: string | null = null): Promise<CommandResult> {
  return api<CommandResult>(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID() }, body: JSON.stringify({ schema_version: 'steerarco.command/1', expected_revision: revision, binding_digest: binding, challenge, parameters }) });
}
