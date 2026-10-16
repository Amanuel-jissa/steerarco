/** Independent provider-neutral Node client. No Python bindings or framework. */
export class GovernanceError extends Error {
  constructor(code, status) { super(code); this.code = code; this.status = status; }
}

function id(value) {
  if (typeof value !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value))
    throw new Error('INVALID_RESOURCE_ID');
  return value.toLowerCase();
}

export class GovernedClient {
  constructor(baseURL, token, {timeoutMs = 15000, maxBytes = 1048576, allowPrivateHTTP = false} = {}) {
    const url = new URL(baseURL);
    if (url.username || url.password || url.search || url.hash || !token || /[\r\n]/.test(token))
      throw new Error('INVALID_ENDPOINT');
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' &&
        (allowPrivateHTTP || ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname))))
      throw new Error('TLS_REQUIRED');
    if (!(timeoutMs > 0 && timeoutMs <= 120000 && maxBytes > 0 && maxBytes <= 4194304))
      throw new Error('INVALID_TRANSPORT_LIMIT');
    this.url = url.href.replace(/\/$/, '') + '/v1/agent';
    this.token = token; this.timeoutMs = timeoutMs; this.maxBytes = maxBytes;
  }

  async request(method, path, payload, key) {
    const headers = {Authorization: `Bearer ${this.token}`, Accept: 'application/json'};
    let body;
    if (payload !== undefined) {
      body = JSON.stringify(payload);
      if (Buffer.byteLength(body) > this.maxBytes) throw new GovernanceError('REQUEST_LIMIT');
      headers['Content-Type'] = 'application/json';
    }
    if (key !== undefined) {
      if (typeof key !== 'string' || !/^[!-~]{1,128}$/.test(key)) throw new Error('INVALID_IDEMPOTENCY_KEY');
      headers['Idempotency-Key'] = key;
    }
    let response;
    try {
      response = await fetch(this.url + path, {method, headers, body,
        redirect: 'error', signal: AbortSignal.timeout(this.timeoutMs)});
    } catch {
      throw new GovernanceError('TRANSPORT_UNCERTAIN');
    }
    const reader = response.body.getReader(); const chunks = []; let bytes = 0;
    try {
      for (;;) {
        const {done, value} = await reader.read(); if (done) break;
        bytes += value.length;
        if (bytes >= this.maxBytes) { await reader.cancel(); throw new GovernanceError('RESPONSE_LIMIT'); }
        chunks.push(value);
      }
    } catch (error) {
      if (error instanceof GovernanceError) throw error;
      throw new GovernanceError('TRANSPORT_UNCERTAIN');
    }
    let result;
    try { result = JSON.parse(Buffer.concat(chunks).toString('utf8')); }
    catch { throw new GovernanceError('INVALID_JSON'); }
    if (!result || Array.isArray(result) || typeof result !== 'object') throw new GovernanceError('INVALID_JSON');
    if (!response.ok) throw new GovernanceError(result.code ?? result.reason_code ?? 'HTTP_ERROR', response.status);
    return result;
  }

  listPackages() { return this.request('GET', '/packages'); }
  /** What the operator currently allows this agent to do; grants no authority. */
  context() { return this.request('GET', '/context'); }
  proposeTask(envelope, key) {
    if (!envelope || !['package,payload,schema_version', 'model_policy,package,payload,schema_version']
        .includes(Object.keys(envelope).sort().join(',')) ||
        envelope.schema_version !== 'steerarco.task_envelope/1' || !envelope.package ||
        Object.keys(envelope.package).sort().join(',') !== 'digest,name,version' ||
        !envelope.payload || typeof envelope.payload.schema_version !== 'string')
      throw new Error('INVALID_TASK_ENVELOPE');
    if (key === undefined) throw new Error('IDEMPOTENCY_KEY_REQUIRED');
    return this.request('POST', '/proposals', envelope, key);
  }
  proposal(proposalID) { return this.request('GET', `/proposals/${id(proposalID)}`); }
  status(root) { return this.request('GET', `/tasks/${id(root)}`); }
  observations(root) { return this.request('GET', `/tasks/${id(root)}/observations`); }
  submitSegment(root, action, args, key) {
    if (typeof action !== 'string' || !args || Array.isArray(args) || typeof args !== 'object')
      throw new Error('INVALID_ACTION_PROPOSAL');
    if (key === undefined) throw new Error('IDEMPOTENCY_KEY_REQUIRED');
    return this.request('POST', `/tasks/${id(root)}/segments`,
      {schema_version: 'steerarco.action_proposal/1', action, arguments: args}, key);
  }
  async waitForReview(root, {timeoutMs = 30000, pollMs = 1000} = {}) {
    if (!(timeoutMs >= 0 && timeoutMs <= 60000 && pollMs >= 50 && pollMs <= 5000))
      throw new Error('INVALID_WAIT_LIMIT');
    const until = Date.now() + timeoutMs;
    for (;;) {
      const result = await this.status(root);
      if (['WAITING_REVIEW', 'PAUSED_REVIEW', 'BLOCKED', 'OUTCOME_UNKNOWN', 'UNCERTAIN', 'RECOVERED',
        'REVOKED', 'EXPIRED', 'FAILED', 'WAITING_CONFIRMATION', 'CANCELLED', 'SUCCEEDED', 'COMPLETED']
        .includes(result.status ?? result.lifecycle)) return result;
      if (Date.now() >= until) return {status: 'WAIT_TIMEOUT', last_observed: result};
      await new Promise(resolve => setTimeout(resolve, Math.min(pollMs, until - Date.now())));
    }
  }
}
