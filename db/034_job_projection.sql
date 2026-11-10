-- One current policy projection and monotonic shared view revision (REQ-27).
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE evaluation_view_versions (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0), state_digest digest256 NOT NULL,
 PRIMARY KEY(tenant_id,bundle_id), FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles);
ALTER TABLE evaluation_view_versions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON evaluation_view_versions FROM PUBLIC;

-- These read checks are shared by the projection and the actual accounting
-- entry points. Reading availability neither reserves nor grants authority.
CREATE FUNCTION evaluation_logical_capacity(t uuid,s uuid,dim text,q bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE a record; b budgets; tq tenant_quotas;BEGIN
 IF q<0 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 SELECT * INTO tq FROM tenant_quotas WHERE tenant_id=t AND dimension=dim;
 IF NOT FOUND OR q>tq.approved-tq.spent-tq.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
 FOR a IN SELECT scope_id FROM ancestor_ids(t,s) LOOP
  SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=a.scope_id AND dimension=dim;
  IF NOT FOUND OR q>b.approved-b.spent-b.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
 END LOOP;
END$$;
ALTER FUNCTION ledger_charge(uuid,uuid,text,bigint) RENAME TO ledger_charge_pre_projection;
CREATE FUNCTION ledger_charge(t uuid,s uuid,dim text,q bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM evaluation_logical_capacity(t,s,dim,q); PERFORM ledger_charge_pre_projection(t,s,dim,q);
END$$;
ALTER FUNCTION ledger_hold(uuid,uuid,uuid,uuid,uuid,text,bigint) RENAME TO ledger_hold_pre_projection;
CREATE FUNCTION ledger_hold(t uuid,r uuid,s uuid,op uuid,ob uuid,dim text,q bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF q<0 OR ((op IS NULL)=(ob IS NULL)) THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 IF NOT EXISTS(SELECT FROM reservations WHERE tenant_id=t AND dimension=dim AND
  ((op IS NOT NULL AND operation_id=op) OR (ob IS NOT NULL AND obligation_id=ob))) THEN
  PERFORM evaluation_logical_capacity(t,s,dim,q);
 END IF;
 PERFORM ledger_hold_pre_projection(t,r,s,op,ob,dim,q);
END$$;

CREATE FUNCTION evaluation_financial_capacity(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE e refund_entitlements; c jsonb:=b.body->'context'; amount_ bigint; fee bigint; total bigint; window_ text;
 dim text; lim financial_limits; win financial_windows;BEGIN
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
 IF NOT FOUND THEN PERFORM fail('IDENTITY_REPREPARATION_REQUIRED'); END IF;
 amount_:=quantity(c->>'amount_minor'); fee:=quantity(coalesce(c->>'fee_ceiling_minor','0'));
 IF amount_<=0 OR fee>9223372036854775807-amount_ THEN PERFORM fail('MONEY_OVERFLOW'); END IF;
 total:=amount_+fee;
 IF NOT EXISTS(SELECT FROM currency_catalog WHERE currency=c->>'currency') THEN PERFORM fail('UNSUPPORTED_CURRENCY'); END IF;
 SELECT body->'evaluation'->>'financial_window' INTO window_ FROM contract_revisions WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND revision=b.contract_revision;
 IF EXISTS(SELECT FROM payment_account_state WHERE tenant_id=b.tenant_id AND canonical_account=e.canonical_account AND environment=e.environment AND (quarantined OR stopped)) THEN PERFORM fail('ACCOUNT_QUARANTINED_OR_STOPPED'); END IF;
 IF EXISTS(SELECT FROM financial_reservations WHERE tenant_id=b.tenant_id AND operation_id=e.operation_id) THEN RETURN; END IF;
 FOR dim IN SELECT v FROM (SELECT 'tenant' AS v UNION SELECT 'account:'||e.environment||':'||e.canonical_account UNION SELECT 'scope:'||scope_id::text FROM ancestor_ids(b.tenant_id,b.scope_id)) keys ORDER BY v LOOP
  SELECT * INTO lim FROM financial_limits WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=c->>'currency';
  IF NOT FOUND OR total>lim.liability_ceiling-lim.liability THEN PERFORM fail('LIABILITY_CEILING_EXCEEDED'); END IF;
  SELECT * INTO win FROM financial_windows WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=c->>'currency' AND window_id=window_;
  IF NOT FOUND OR win.starts_at>clock_timestamp() OR win.ends_at<=clock_timestamp() THEN PERFORM fail('FINANCIAL_WINDOW_UNAVAILABLE'); END IF;
  IF total>win.approved-win.spent-win.held THEN PERFORM fail('MONEY_BUDGET_EXCEEDED'); END IF;
 END LOOP;
END$$;
ALTER FUNCTION financial_reserve(execution_bundles) RENAME TO financial_reserve_pre_projection;
CREATE FUNCTION financial_reserve(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM financial_lock(b.tenant_id); PERFORM evaluation_financial_capacity(b); PERFORM financial_reserve_pre_projection(b);
END$$;

CREATE FUNCTION evaluation_action_reason(b execution_bundles,snap jsonb,m memberships,action_ text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE effective_ text:=action_; r roots; o operations; refund_ operations; notice_ operations; w workflow_runs;
 name_ text; closed_ boolean; owner_ boolean; counts_ bigint; reads_ bigint:=1; attempts_ bigint:=1; bytes_ bigint:=256; dim text;BEGIN
 SELECT * INTO r FROM roots WHERE tenant_id=b.tenant_id AND root_id=b.root_id;
 SELECT o_.* INTO refund_ FROM operations o_ JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=b.tenant_id AND e.bundle_id=b.bundle_id AND e.role='refund';
 SELECT o_.* INTO notice_ FROM operations o_ JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=b.tenant_id AND e.bundle_id=b.bundle_id AND e.role='notice';
 SELECT * INTO w FROM workflow_runs WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
 name_:=workflow_node(w)->'block'->>'name';
 closed_:=EXISTS(SELECT FROM bundle_dispositions WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id);
 owner_:=r.owner_id=m.principal_id AND m.principal_kind='HUMAN' AND m.role='owner';
 IF action_='inspect_evidence' THEN RETURN 'ALLOWED'; END IF;
 IF m.role='viewer' THEN RETURN 'READ_ONLY_ROLE'; END IF;
 IF m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN RETURN 'POLICY_DENIED'; END IF;
 IF m.principal_kind='AGENT' AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=b.tenant_id AND principal_id=m.principal_id AND revoked_at IS NULL
  AND scope_id IN(SELECT scope_id FROM ancestor_ids(b.tenant_id,b.scope_id))) THEN RETURN 'SCOPE_DENIED'; END IF;
 IF action_ IN('approve_bundle','acknowledge_quarantine','close_unknown','close_notice_unknown','authorize_reprepare') THEN
  PERFORM require_authority();
  IF action_<>'approve_bundle' AND NOT owner_ THEN RETURN 'OWNER_REQUIRED'; END IF;
 ELSIF m.principal_kind NOT IN('HUMAN','AGENT') THEN RETURN 'CALLER_ACTION_REQUIRED'; END IF;
 IF action_ IN('stop_tenant','stop_account') THEN
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN RETURN 'OWNER_REQUIRED'; END IF;
  IF action_='stop_tenant' AND (SELECT stopped FROM tenants WHERE tenant_id=b.tenant_id) THEN RETURN 'ALREADY_STOPPED'; END IF;
  IF action_='stop_account' AND snap->'financial'->'account'->>'stopped'='true' THEN RETURN 'ALREADY_STOPPED'; END IF;
  RETURN 'ALLOWED';
 ELSIF action_='stop' THEN
  IF m.principal_kind<>'HUMAN' OR (r.owner_id<>m.principal_id AND m.role<>'admin') THEN RETURN 'OWNER_REQUIRED'; END IF;
  IF r.lifecycle='STOP_REQUESTED' THEN RETURN 'ALREADY_STOPPED'; END IF;
  IF closed_ THEN RETURN 'CLOSED_UNCERTAIN'; END IF;
  RETURN 'ALLOWED';
 ELSIF action_='acknowledge_quarantine' THEN
  IF snap->'financial'->'account'->>'quarantined' IS DISTINCT FROM 'true' THEN RETURN 'NOT_QUARANTINED'; END IF;
  IF EXISTS(SELECT FROM financial_limits WHERE tenant_id=b.tenant_id AND liability>liability_ceiling) THEN RETURN 'LIABILITY_CEILING_EXCEEDED'; END IF;
  RETURN 'ALLOWED';
 ELSIF action_ IN('close_unknown','close_notice_unknown') THEN
  IF closed_ THEN RETURN 'CLOSED_UNCERTAIN'; END IF;
  o:=CASE WHEN action_='close_unknown' THEN refund_ ELSE notice_ END;
  RETURN CASE WHEN o.state='OUTCOME_UNKNOWN' THEN 'ALLOWED' ELSE 'UNKNOWN_OUTCOME_REQUIRED' END;
 ELSIF action_='authorize_reprepare' THEN
  IF EXISTS(SELECT FROM operations o_ JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=b.tenant_id AND e.bundle_id=b.bundle_id AND o_.attempt_count<>0)
   OR snap->>'reprepared_as' IS NOT NULL THEN RETURN 'CONSUMED_INTENT_CANNOT_REPREPARE'; END IF;
  RETURN 'ALLOWED';
 ELSIF action_='resume_workflow' THEN
  IF w.state<>'PAUSED' OR workflow_node(w)->'config'->>'resume' IS NULL THEN RETURN 'UNSAFE_RESUME_POINT'; END IF;
  IF w.observation_reads>=workflow_observation_limit(w) THEN RETURN 'OBSERVATION_LIMIT'; END IF;
  effective_:='observe_refund';
 ELSIF action_='run_workflow' THEN
  IF w.bundle_id IS NULL THEN RETURN 'PUBLISHED_WORKFLOW_REQUIRED'; END IF;
  IF w.state<>'RUNNING' THEN RETURN 'WORKFLOW_PAUSED_OR_TERMINAL'; END IF;
  IF name_='refund.create' THEN effective_:='admit_refund';
  ELSIF name_='notice.send' THEN effective_:='admit_notice';
  ELSIF name_='refund.observe' THEN effective_:='observe_refund';
  ELSIF name_='approval.exact' THEN
   PERFORM bundle_gate(b);
   IF refund_.state<>'RESERVED' THEN RETURN 'RESERVATION_REQUIRED'; END IF;
   RETURN 'ALLOWED';
  ELSE
   PERFORM bundle_gate(b,false);
   IF name_='payment.inspect' THEN effective_:='refresh_payment'; ELSE RETURN 'ALLOWED'; END IF;
  END IF;
 END IF;
 IF effective_ IN('observe_refund','observe_notice','refresh_payment') THEN
  o:=CASE WHEN effective_='observe_notice' THEN notice_ ELSE refund_ END;
  IF o.operation_id IS NULL THEN RETURN 'UNSUPPORTED_EFFECT'; END IF;
  IF effective_='refresh_payment' THEN
   IF o.attempt_count<>0 OR o.state NOT IN('PROPOSED','RESERVED') THEN RETURN 'INVOCATION_CONSUMED'; END IF;
   SELECT count(*) INTO counts_ FROM events WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND kind='evaluation.payment_refresh_admit';
  ELSIF o.attempt_count<>1 THEN RETURN 'ATTEMPT_REQUIRED';
  ELSIF effective_='observe_notice' THEN
   SELECT count(*) INTO counts_ FROM events WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND kind='evaluation.notice_read_admit';
  ELSE
   IF w.bundle_id IS NOT NULL THEN
    IF w.observation_reads>=workflow_observation_limit(w) THEN RETURN 'OBSERVATION_LIMIT'; END IF;
    IF name_='refund.observe' AND coalesce((w.node_reads->>w.node_id)::bigint,0)>=quantity(workflow_node(w)->'config'->>'max_reads') THEN RETURN 'OBSERVATION_LIMIT'; END IF;
   ELSE SELECT count(*) INTO counts_ FROM events WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND kind='bundle.observation_admitted'; END IF;
  END IF;
  IF counts_>=8 THEN RETURN 'OBSERVATION_LIMIT'; END IF;
 ELSIF effective_='approve_bundle' THEN
  IF m.principal_kind<>'HUMAN' OR (r.owner_id<>m.principal_id AND m.role<>'admin') THEN RETURN 'OWNER_REQUIRED'; END IF;
  IF NOT EXISTS(SELECT FROM workflow_role_grants WHERE tenant_id=b.tenant_id AND principal_id=m.principal_id AND capability='job_approver' AND revoked_at IS NULL) THEN RETURN 'JOB_APPROVER_REQUIRED'; END IF;
  IF EXISTS(SELECT FROM bundle_approvals WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id) THEN RETURN 'ALREADY_APPROVED'; END IF;
  IF w.bundle_id IS NOT NULL AND (w.state<>'RUNNING' OR name_<>'approval.exact') THEN RETURN 'WORKFLOW_CURSOR_BLOCKED'; END IF;
  IF clock_timestamp()>=b.review_until THEN RETURN 'APPROVAL_EXPIRED'; END IF;
  PERFORM bundle_gate(b,false); PERFORM require_bundle_runtime(b.body); RETURN 'ALLOWED';
 ELSIF effective_='decline_bundle' THEN
  IF m.principal_kind<>'HUMAN' OR (r.owner_id<>m.principal_id AND m.role<>'admin') THEN RETURN 'OWNER_REQUIRED'; END IF;
  RETURN CASE WHEN w.state='RUNNING' AND name_='approval.exact' THEN 'ALLOWED' ELSE 'WORKFLOW_CURSOR_BLOCKED' END;
 ELSIF effective_='reserve_branch' THEN
  IF refund_.state<>'PROPOSED' THEN RETURN 'RESERVATION_NOT_REQUIRED'; END IF;
  PERFORM bundle_gate(b); PERFORM require_bundle_runtime(b.body); PERFORM evaluation_financial_capacity(b);
  FOR dim IN SELECT dimension FROM bundle_effects WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id LOOP PERFORM evaluation_logical_capacity(b.tenant_id,b.scope_id,dim,1); END LOOP;
  RETURN 'ALLOWED';
 ELSIF effective_ IN('admit_refund','admit_notice') THEN
  o:=CASE WHEN effective_='admit_refund' THEN refund_ ELSE notice_ END;
  IF o.operation_id IS NULL THEN RETURN 'UNSUPPORTED_EFFECT'; END IF;
  IF o.attempt_count<>0 THEN RETURN 'INVOCATION_CONSUMED'; END IF;
  IF o.state<>'RESERVED' THEN RETURN 'RESERVATION_REQUIRED'; END IF;
  IF w.bundle_id IS NOT NULL AND (w.state<>'RUNNING' OR name_ IS DISTINCT FROM (CASE effective_ WHEN 'admit_refund' THEN 'refund.create' ELSE 'notice.send' END)) THEN RETURN 'WORKFLOW_CURSOR_BLOCKED'; END IF;
  IF w.bundle_id IS NOT NULL AND action_ IN('admit_refund','admit_notice') THEN RETURN 'USE_PUBLISHED_WORKFLOW'; END IF;
  PERFORM bundle_gate(b); PERFORM require_bundle_runtime(b.body);
  IF NOT EXISTS(SELECT FROM scopes s JOIN memberships member_ ON member_.tenant_id=s.tenant_id AND member_.principal_id=s.principal_id WHERE s.tenant_id=b.tenant_id AND s.scope_id=b.scope_id AND member_.revoked_at IS NULL AND member_.entitlement->>'evaluation'='true') THEN RETURN 'POLICY_DENIED'; END IF;
  IF effective_='admit_notice' AND (snap->'processing'->>'state'<>'ISSUED' OR snap->'processing'->>'incident'='true' OR refund_.state<>'SUCCEEDED') THEN RETURN 'ISSUANCE_REQUIRED'; END IF;
  IF EXISTS(SELECT FROM operations WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND operation_id<>o.operation_id AND state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')) THEN RETURN 'ROOT_EFFECT_PENDING'; END IF;
  attempts_:=2; bytes_:=o.request_bytes+256;
 ELSE RETURN 'UNSUPPORTED_COMMAND'; END IF;
 PERFORM evaluation_logical_capacity(b.tenant_id,b.scope_id,'read_calls',reads_);
 PERFORM evaluation_logical_capacity(b.tenant_id,b.scope_id,'attempt_calls',attempts_);
 PERFORM evaluation_logical_capacity(b.tenant_id,b.scope_id,'app_egress_bytes',bytes_);
 IF w.bundle_id IS NOT NULL THEN PERFORM workflow_capacity(b,jsonb_build_object('read_calls',reads_::text,'attempt_calls',attempts_::text,'app_egress_bytes',bytes_::text)); END IF;
 RETURN 'ALLOWED';
EXCEPTION WHEN raise_exception THEN RETURN SQLERRM;
END$$;

CREATE FUNCTION evaluation_job_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b execution_bundles; m memberships; snap jsonb; decisions jsonb:='[]'; action_ text; reason_ text;
 global_ jsonb; old evaluation_view_versions; digest_ text; rev bigint; policy_ text; fresh_ boolean;BEGIN
 m:=gate(); SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=id;
 IF NOT FOUND OR NOT can_read_root(b.root_id) THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM lock_chain(b.tenant_id,b.root_id,b.scope_id); PERFORM financial_lock(b.tenant_id);
 snap:=bundle_snapshot(id);
 BEGIN PERFORM bundle_gate(b); policy_:='ALLOWED'; EXCEPTION WHEN raise_exception THEN policy_:=SQLERRM; END;
 fresh_:=coalesce((snap->'payment_evidence'->>'valid_until')::timestamptz>clock_timestamp(),false);
 global_:=jsonb_build_object('snapshot',snap,'forward_reason',policy_,'payment_fresh',fresh_,
  'tenant',(SELECT to_jsonb(t) FROM tenants t WHERE tenant_id=b.tenant_id),
  'memberships',(SELECT jsonb_agg(to_jsonb(x) ORDER BY principal_id,role) FROM memberships x WHERE tenant_id=b.tenant_id),
  'roles',(SELECT jsonb_agg(to_jsonb(x) ORDER BY principal_id,capability) FROM workflow_role_grants x WHERE tenant_id=b.tenant_id),
  'quotas',(SELECT jsonb_agg(to_jsonb(x) ORDER BY dimension) FROM tenant_quotas x WHERE tenant_id=b.tenant_id));
 digest_:=encode(sha256(convert_to(global_::text,'UTF8')),'hex');
 SELECT * INTO old FROM evaluation_view_versions WHERE tenant_id=b.tenant_id AND bundle_id=id FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO evaluation_view_versions VALUES(b.tenant_id,id,1,digest_); rev:=1;
 ELSIF old.state_digest<>digest_ THEN
  UPDATE evaluation_view_versions SET revision=revision+1,state_digest=digest_ WHERE tenant_id=b.tenant_id AND bundle_id=id RETURNING revision INTO rev;
 ELSE rev:=old.revision; END IF;
 FOREACH action_ IN ARRAY ARRAY['inspect_evidence','approve_bundle','reserve_branch','admit_refund','admit_notice','run_workflow','resume_workflow',
  'observe_refund','observe_notice','refresh_payment','stop','stop_account','stop_tenant','acknowledge_quarantine','close_unknown','close_notice_unknown','authorize_reprepare','decline_bundle'] LOOP
  reason_:=evaluation_action_reason(b,snap,m,action_);
  decisions:=decisions||jsonb_build_array(jsonb_build_object('action',action_,'allowed',reason_='ALLOWED','reason',reason_));
 END LOOP;
 RETURN snap||jsonb_build_object('projection',jsonb_build_object('view_revision',rev::text,'decisions',decisions,'forward_reason',policy_,
  'payment_fresh',fresh_,'principal_id',m.principal_id,'tenant_stopped',(SELECT stopped FROM tenants WHERE tenant_id=b.tenant_id),
  'tenant_budgets',(SELECT jsonb_agg(to_jsonb(q) ORDER BY dimension) FROM tenant_quotas q WHERE tenant_id=b.tenant_id)));
END$$;

CREATE FUNCTION evaluation_approve_bundle(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE snap jsonb; h text; old command_dedup; b execution_bundles;BEGIN
 PERFORM require_authority(); PERFORM gate(true);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['bundle_id','digest','challenge_digest','expected_view_revision']
  OR (p-ARRAY['bundle_id','digest','challenge_digest','expected_view_revision'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 -- Match the legacy approval command's key-before-root lock order.
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'bundle.approve'||key_,0));
 snap:=evaluation_job_snapshot((p->>'bundle_id')::uuid); h:=kernel_semantic_digest('evaluation-approve',p);
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.approve' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN snap; END IF;
 IF p->>'expected_view_revision' IS DISTINCT FROM snap->'projection'->>'view_revision' THEN PERFORM fail('VIEW_REVISION_CHANGED'); END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=(p->>'bundle_id')::uuid;
 IF NOT EXISTS(SELECT FROM jsonb_array_elements(snap->'projection'->'decisions') d WHERE d->>'action'='approve_bundle' AND d->>'allowed'='true') THEN PERFORM fail((SELECT d->>'reason' FROM jsonb_array_elements(snap->'projection'->'decisions') d WHERE d->>'action'='approve_bundle')); END IF;
 PERFORM bundle_command('approve',key_,p-'expected_view_revision');
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.approve',key_,h,'{}');
 RETURN evaluation_job_snapshot(b.bundle_id);
END$$;
REVOKE ALL ON FUNCTION evaluation_logical_capacity(uuid,uuid,text,bigint),ledger_charge_pre_projection(uuid,uuid,text,bigint),ledger_charge(uuid,uuid,text,bigint),
 ledger_hold_pre_projection(uuid,uuid,uuid,uuid,uuid,text,bigint),ledger_hold(uuid,uuid,uuid,uuid,uuid,text,bigint),evaluation_financial_capacity(execution_bundles),
 financial_reserve_pre_projection(execution_bundles),financial_reserve(execution_bundles),evaluation_action_reason(execution_bundles,jsonb,memberships,text),evaluation_job_snapshot(uuid),evaluation_approve_bundle(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evaluation_job_snapshot(uuid) TO steerarco_api,steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_approve_bundle(text,jsonb) TO steerarco_authority;
INSERT INTO schema_migrations VALUES('034_job_projection',now());
COMMIT;
