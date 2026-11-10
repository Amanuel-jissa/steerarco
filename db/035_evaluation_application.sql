-- Customer application records. Nomination, dispatch requests and human grants
-- are separate. A gateway receipt is never a provider dispatch permit.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE evaluation_case_access (
 tenant_id uuid NOT NULL REFERENCES tenants, case_id text NOT NULL, client_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,case_id));
CREATE TABLE evaluation_proposals (
 tenant_id uuid NOT NULL, proposal_id uuid NOT NULL, actor_id uuid NOT NULL,
 case_id text NOT NULL, workflow_digest digest256 NOT NULL, note text NOT NULL CHECK(length(note)<=4000),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), root_id uuid,
 PRIMARY KEY(tenant_id,proposal_id), FOREIGN KEY(tenant_id,case_id) REFERENCES evaluation_case_access);
CREATE TABLE evaluation_jobs (
 tenant_id uuid NOT NULL, root_id uuid NOT NULL, scope_id uuid NOT NULL, workflow_digest digest256 NOT NULL,
 case_id text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,root_id), FOREIGN KEY(tenant_id,root_id) REFERENCES roots,
 FOREIGN KEY(tenant_id,workflow_digest) REFERENCES workflow_versions);
CREATE TABLE evaluation_requests (
 tenant_id uuid NOT NULL, request_id uuid NOT NULL DEFAULT gen_random_uuid(), actor_id uuid NOT NULL,
 command_key text NOT NULL, request_digest digest256 NOT NULL, root_id uuid NOT NULL,
 action text NOT NULL, payload jsonb NOT NULL, claimed_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,request_id), UNIQUE(tenant_id,actor_id,command_key),
 FOREIGN KEY(tenant_id,root_id) REFERENCES evaluation_jobs);
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['evaluation_case_access','evaluation_proposals','evaluation_jobs','evaluation_requests'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;

CREATE FUNCTION evaluation_case(id text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships; result jsonb;BEGIN
 m:=gate();
 SELECT jsonb_build_object('case_id',a.case_id,'client_id',a.client_id,'context',c.body->'context',
  'case_digest',c.digest,'template_id',ref.template_id,'template_digest',ref.digest,
  'valid_until',h.valid_until,'fresh',h.valid_until>clock_timestamp()) INTO result
 FROM evaluation_case_access a JOIN trusted_case_heads h USING(tenant_id,case_id)
 JOIN trusted_cases c ON c.tenant_id=h.tenant_id AND c.case_id=h.case_id AND c.revision=h.revision
 JOIN reviewed_obligation_templates ref ON ref.template_id=c.body->>'template_id'
 WHERE a.tenant_id=current_tenant() AND a.case_id=id AND
  ((m.principal_kind='SERVICE' AND m.role='service') OR m.entitlement->'client_ids' ? a.client_id::text);
 IF result IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
 RETURN result;
END$$;

CREATE FUNCTION evaluation_index(kind_ text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships; result jsonb;BEGIN
 m:=gate();
 IF kind_='cases' THEN
  SELECT coalesce(jsonb_agg(evaluation_case(case_id) ORDER BY case_id),'[]') INTO result FROM evaluation_case_access
  WHERE tenant_id=current_tenant() AND m.entitlement->'client_ids' ? client_id::text;
 ELSIF kind_='jobs' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(j)||jsonb_build_object('bundle_id',b.bundle_id) ORDER BY j.created_at DESC),'[]') INTO result
  FROM evaluation_jobs j LEFT JOIN execution_bundles b USING(tenant_id,root_id)
  WHERE j.tenant_id=current_tenant() AND can_read_root(j.root_id);
 ELSIF kind_='proposals' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(p) ORDER BY p.created_at DESC),'[]') INTO result FROM evaluation_proposals p
  JOIN evaluation_case_access a USING(tenant_id,case_id) WHERE p.tenant_id=current_tenant()
  AND (p.actor_id=current_principal() OR (m.principal_kind='HUMAN' AND m.role IN('owner','admin') AND m.entitlement->'client_ids' ? a.client_id::text));
 ELSIF kind_='admin' THEN
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
  result:=jsonb_build_object('memberships',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY principal_id,role),'[]') FROM memberships x WHERE tenant_id=current_tenant()),
   'workflow_roles',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY principal_id,capability),'[]') FROM workflow_role_grants x WHERE tenant_id=current_tenant()),
   'quotas',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY dimension),'[]') FROM tenant_quotas x WHERE tenant_id=current_tenant()),
   'accounts',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY canonical_account),'[]') FROM payment_account_state x WHERE tenant_id=current_tenant()),
   'limits',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY dimension_key,currency),'[]') FROM financial_limits x WHERE tenant_id=current_tenant()),
   'windows',(SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY dimension_key,currency,window_id),'[]') FROM financial_windows x WHERE tenant_id=current_tenant()),
   'audit',(SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') FROM (SELECT * FROM authority_events WHERE tenant_id=current_tenant() ORDER BY created_at DESC LIMIT 200) x),
   'tenant_stopped',(SELECT stopped FROM tenants WHERE tenant_id=current_tenant()));
 ELSE PERFORM fail('NOT_FOUND'); END IF;
 RETURN result;
END$$;

CREATE FUNCTION evaluation_action(key_ text,id uuid,action_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships; j jsonb; snap jsonb; b execution_bundles; reason_ text; h text; old command_dedup; args_ jsonb;BEGIN
 -- Obtain the tenant write lock before gate's shared lock for global narrowing.
 IF action_='stop_tenant' THEN PERFORM 1 FROM tenants WHERE tenant_id=current_tenant() FOR UPDATE; END IF;
 m:=gate(); j:=evaluation_job(id);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR action_ NOT IN('reserve_branch','stop','stop_account','stop_tenant','decline_bundle','acknowledge_quarantine','close_unknown','close_notice_unknown')
  OR NOT p ? 'expected_view_revision' OR (p-ARRAY['expected_view_revision','reason','exposure_digest','expected_revision'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-action',jsonb_build_object('root_id',id,'action',action_,'payload',p));
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'eval-action'||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.action' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN evaluation_job_snapshot((j->>'bundle_id')::uuid); END IF;
 snap:=evaluation_job_snapshot((j->>'bundle_id')::uuid);
 IF snap->'projection'->>'view_revision' IS DISTINCT FROM p->>'expected_view_revision' THEN PERFORM fail('VIEW_CHANGED'); END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=(j->>'bundle_id')::uuid;
 reason_:=evaluation_action_reason(b,snap,m,action_); IF reason_<>'ALLOWED' THEN PERFORM fail(reason_); END IF;
 args_:=(p-'expected_view_revision')||jsonb_build_object('bundle_id',b.bundle_id);
 IF action_='reserve_branch' THEN PERFORM bundle_command('reserve',key_,jsonb_build_object('bundle_id',b.bundle_id));
 ELSIF action_='stop' THEN PERFORM kernel_command('cancel',key_,jsonb_build_object('root_id',id));
 ELSIF action_='stop_account' THEN PERFORM operator_narrow('account_stop',jsonb_build_object('account',j->'context'->>'account','environment',j->'context'->>'environment'));
 ELSIF action_='stop_tenant' THEN PERFORM operator_narrow('tenant_stop','{}');
 ELSIF action_='decline_bundle' THEN PERFORM workflow_step('decline',key_,jsonb_build_object('bundle_id',b.bundle_id,'expected_revision',snap->'workflow_run'->>'revision'));
 ELSIF action_='close_notice_unknown' THEN PERFORM evaluation_recovery_command('close_notice_unknown',key_,args_);
 ELSE PERFORM bundle_command(CASE action_ WHEN 'acknowledge_quarantine' THEN 'quarantine_ack' ELSE action_ END,key_,args_); END IF;
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.action',key_,h,jsonb_build_object('root_id',id));
 RETURN evaluation_job_snapshot(b.bundle_id);
END$$;

CREATE FUNCTION evaluation_nominate(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships; c jsonb; h text; old command_dedup; result jsonb;BEGIN
 m:=gate();
 IF m.principal_kind NOT IN('AGENT','HUMAN') OR m.role='viewer' OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true'
  OR EXISTS(SELECT FROM tenants WHERE tenant_id=current_tenant() AND stopped) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['case_id','workflow_digest','note'] OR (p-ARRAY['case_id','workflow_digest','note'])<>'{}'
  OR jsonb_typeof(p->'note')<>'string' OR length(p->>'note')>4000 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 c:=evaluation_case(p->>'case_id'); h:=kernel_semantic_digest('evaluation-nominate',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'nominate'||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.nominate' AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN (SELECT to_jsonb(x) FROM evaluation_proposals x WHERE tenant_id=current_tenant() AND proposal_id=(old.response_reference->>'proposal_id')::uuid);
 END IF;
 IF NOT EXISTS(SELECT FROM workflow_versions WHERE tenant_id=current_tenant() AND digest=p->>'workflow_digest' AND template_id=c->>'template_id')
  OR EXISTS(SELECT FROM workflow_revocations WHERE tenant_id=current_tenant() AND digest=p->>'workflow_digest') THEN PERFORM fail('WORKFLOW_NOT_PUBLISHED'); END IF;
 INSERT INTO evaluation_proposals(tenant_id,proposal_id,actor_id,case_id,workflow_digest,note)
  VALUES(current_tenant(),gen_random_uuid(),current_principal(),p->>'case_id',p->>'workflow_digest',p->>'note') RETURNING to_jsonb(evaluation_proposals.*) INTO result;
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.nominate',key_,h,result);
 RETURN result;
END$$;

CREATE FUNCTION evaluation_job(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE result jsonb;BEGIN
 PERFORM gate(); IF NOT can_read_root(id) THEN PERFORM fail('NOT_FOUND'); END IF;
 SELECT to_jsonb(j)||jsonb_build_object('bundle_id',b.bundle_id,'context',c.body->'evaluation'->'binding') INTO result
 FROM evaluation_jobs j JOIN roots r USING(tenant_id,root_id)
 JOIN contract_revisions c ON c.tenant_id=r.tenant_id AND c.root_id=r.root_id AND c.revision=r.current_revision
 LEFT JOIN execution_bundles b ON b.tenant_id=j.tenant_id AND b.root_id=j.root_id
 WHERE j.tenant_id=current_tenant() AND j.root_id=id;
 IF result IS NULL THEN PERFORM fail('NOT_FOUND'); END IF; RETURN result;
END$$;

CREATE FUNCTION evaluation_create_job(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships; c jsonb; v workflow_versions; w financial_windows; h text; old command_dedup;
 id uuid:=gen_random_uuid(); sid uuid:=gen_random_uuid(); leaf uuid; contract_ jsonb; budgets_ jsonb; deadline_ timestamptz;
 cap bigint; dim text; windows_ jsonb:='[]'; proposal_ evaluation_proposals;BEGIN
 PERFORM require_authority(); m:=gate(true);
 IF m.role NOT IN('owner','admin') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['case_id','case_digest','template_digest','workflow_digest','window_id','exposure_limit_minor','budgets','deadline','agent_id','proposal_id']
  OR (p-ARRAY['case_id','case_digest','template_digest','workflow_digest','window_id','exposure_limit_minor','budgets','deadline','agent_id','proposal_id'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-create',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'create-job'||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.create' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN evaluation_job((old.response_reference->>'root_id')::uuid); END IF;
 c:=evaluation_case(p->>'case_id');
 IF c->>'fresh'<>'true' OR c->>'case_digest' IS DISTINCT FROM p->>'case_digest' OR c->>'template_digest' IS DISTINCT FROM p->>'template_digest' THEN PERFORM fail('STALE_CASE_EVIDENCE'); END IF;
 SELECT * INTO v FROM workflow_versions WHERE tenant_id=current_tenant() AND digest=p->>'workflow_digest' FOR SHARE;
 IF NOT FOUND OR v.template_id<>c->>'template_id' OR EXISTS(SELECT FROM workflow_revocations WHERE tenant_id=current_tenant() AND digest=v.digest) THEN PERFORM fail('INTENT_OBLIGATIONS_MISMATCH'); END IF;
 IF p->>'proposal_id' IS NOT NULL THEN
  SELECT * INTO proposal_ FROM evaluation_proposals WHERE tenant_id=current_tenant() AND proposal_id=(p->>'proposal_id')::uuid FOR UPDATE;
  IF NOT FOUND OR proposal_.root_id IS NOT NULL OR proposal_.case_id<>c->>'case_id' OR proposal_.workflow_digest<>v.digest THEN PERFORM fail('PROPOSAL_CONFLICT'); END IF;
 END IF;
 IF p->>'agent_id' IS NOT NULL AND NOT EXISTS(SELECT FROM memberships WHERE tenant_id=current_tenant() AND principal_id=(p->>'agent_id')::uuid
  AND principal_kind='AGENT' AND revoked_at IS NULL AND entitlement->>'evaluation'='true' AND entitlement->'client_ids' ? (c->>'client_id')) THEN PERFORM fail('AGENT_GRANT_REQUIRED'); END IF;
 deadline_:=(p->>'deadline')::timestamptz;
 IF deadline_<=clock_timestamp() OR deadline_>clock_timestamp()+interval '24 hours' THEN PERFORM fail('INVALID_DEADLINE'); END IF;
 cap:=quantity(p->>'exposure_limit_minor');
 IF cap<quantity(c->'context'->>'amount_minor')::numeric+quantity(coalesce(c->'context'->>'fee_ceiling_minor','0')) THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
 budgets_:=p->'budgets';
 IF jsonb_typeof(budgets_)<>'object' OR NOT budgets_ ?& ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes']
  OR (budgets_-ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 FOR dim IN SELECT jsonb_object_keys(budgets_) LOOP
  IF quantity(budgets_->>dim)>quantity(v.compiled->'maximum_costs'->>dim) THEN PERFORM fail('WORKFLOW_BUDGET_EXCEEDED'); END IF;
 END LOOP;
 SELECT * INTO w FROM financial_windows WHERE tenant_id=current_tenant() AND dimension_key='tenant' AND currency=c->'context'->>'currency' AND window_id=p->>'window_id';
 IF NOT FOUND OR clock_timestamp()<w.starts_at OR clock_timestamp()>=w.ends_at THEN PERFORM fail('FINANCIAL_WINDOW_REQUIRED'); END IF;
 contract_:=jsonb_build_object('schema_version','steerarco.evaluation_contract/2','tenant_id',current_tenant(),'root_id',id,'owner_id',current_principal(),'client_id',c->>'client_id',
  'deadline',to_char(deadline_ AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
  'scope',jsonb_build_object('evaluation_binding',c->'context'),'evaluation',jsonb_build_object('binding',c->'context','financial_window',p->>'window_id'),
  'limits',jsonb_build_object('max_nodes','128','max_depth','4','max_leaves','16'),'budgets',budgets_);
 PERFORM kernel_command('draft','eval-draft:'||id::text,jsonb_build_object('root_id',id,'scope_id',sid,'contract',contract_,'contract_digest',kernel_semantic_digest('task',contract_),'budgets',budgets_,'deadline',contract_->>'deadline'));
 PERFORM kernel_command('confirm','eval-confirm:'||id::text,jsonb_build_object('root_id',id,'expected_revision','1','contract_digest',kernel_semantic_digest('task',contract_),'challenge_digest',h));
 PERFORM intent_confirm('eval-intent:'||id::text,jsonb_build_object('root_id',id,'expected_revision','1','case_digest',c->>'case_digest','template_digest',c->>'template_digest'));
 leaf:=sid;
 IF p->>'agent_id' IS NOT NULL THEN
  leaf:=gen_random_uuid();
  PERFORM kernel_command('delegate','eval-delegate:'||id::text,jsonb_build_object('root_id',id,'scope_id',leaf,'parent_scope_id',sid,'principal_id',p->>'agent_id','scope',contract_->'scope','budgets',budgets_));
 END IF;
 FOR dim IN SELECT DISTINCT 'scope:'||x::text FROM unnest(ARRAY[sid,leaf]) x LOOP
  windows_:=windows_||jsonb_build_array(jsonb_build_object('dimension_key',dim,'currency',w.currency,'window_id',w.window_id,'approved',cap::text,'liability_ceiling',cap::text,
   'starts_at',w.starts_at,'ends_at',w.ends_at,'timezone','UTC','recurrence','FIXED'));
 END LOOP;
 PERFORM financial_configure(jsonb_build_object('limits',windows_));
 INSERT INTO evaluation_jobs(tenant_id,root_id,scope_id,workflow_digest,case_id) VALUES(current_tenant(),id,leaf,v.digest,c->>'case_id');
 UPDATE evaluation_proposals SET root_id=id WHERE tenant_id=current_tenant() AND proposal_id=proposal_.proposal_id;
 PERFORM authority_audit('evaluation.create',key_,p);
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.create',key_,h,jsonb_build_object('root_id',id));
 RETURN evaluation_job(id);
END$$;

CREATE FUNCTION evaluation_request(key_ text,id uuid,action_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships; j jsonb; snap jsonb; b execution_bundles; h text; old evaluation_requests; reason_ text; result jsonb;BEGIN
 m:=gate(); j:=evaluation_job(id);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR action_ IS NULL OR action_ NOT IN('prepare','run_workflow','resume_workflow','observe_refund','observe_notice','refresh_payment') OR p IS DISTINCT FROM '{}'::jsonb THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-request',jsonb_build_object('root_id',id,'action',action_,'payload',p));
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'eval-request'||key_,0));
 SELECT * INTO old FROM evaluation_requests WHERE tenant_id=current_tenant() AND actor_id=current_principal() AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN jsonb_build_object('fresh',false,'request_id',old.request_id); END IF;
 IF m.entitlement->>'evaluation' IS DISTINCT FROM 'true' OR m.role='viewer' OR m.principal_kind NOT IN('HUMAN','AGENT') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF m.principal_kind='AGENT' AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=current_tenant() AND root_id=id AND scope_id=(j->>'scope_id')::uuid AND principal_id=current_principal() AND revoked_at IS NULL) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF action_='prepare' THEN
  IF EXISTS(SELECT FROM roots WHERE tenant_id=current_tenant() AND root_id=id AND (lifecycle<>'CONFIRMED' OR deadline<=clock_timestamp()))
   OR EXISTS(SELECT FROM tenants WHERE tenant_id=current_tenant() AND stopped) THEN PERFORM fail('POLICY_DENIED'); END IF;
 ELSE
  snap:=evaluation_job_snapshot((j->>'bundle_id')::uuid);
  SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=(j->>'bundle_id')::uuid;
  reason_:=evaluation_action_reason(b,snap,m,action_);
  IF reason_<>'ALLOWED' THEN PERFORM fail(reason_); END IF;
  IF action_='resume_workflow' THEN
   PERFORM workflow_step('resume',key_,jsonb_build_object('bundle_id',b.bundle_id,'expected_revision',snap->'workflow_run'->>'revision'));
   action_:='run_workflow';
  END IF;
 END IF;
 INSERT INTO evaluation_requests(tenant_id,actor_id,command_key,request_digest,root_id,action,payload)
 VALUES(current_tenant(),current_principal(),key_,h,id,action_,p) RETURNING jsonb_build_object('fresh',true,'request_id',request_id) INTO result;
 RETURN result;
END$$;

CREATE FUNCTION evaluation_claim(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE q evaluation_requests; m memberships; j jsonb; b execution_bundles; snap jsonb; reason_ text;BEGIN
 PERFORM bundle_broker();
 SELECT * INTO q FROM evaluation_requests WHERE tenant_id=current_tenant() AND request_id=id FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF q.claimed_at IS NOT NULL THEN RETURN jsonb_build_object('fresh',false,'root_id',q.root_id); END IF;
 -- Recheck the authenticated requester's current membership and scope. Provider
 -- dispatch still requires the broker's distinct, fresh final admission (C3).
 PERFORM set_config('steerarco.principal_id',q.actor_id::text,true); m:=gate(); j:=evaluation_job(q.root_id);
 IF m.role='viewer' OR m.principal_kind NOT IN('HUMAN','AGENT') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF m.principal_kind='AGENT' AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=q.tenant_id AND scope_id=(j->>'scope_id')::uuid AND principal_id=q.actor_id AND revoked_at IS NULL) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF q.action<>'prepare' THEN
  snap:=evaluation_job_snapshot((j->>'bundle_id')::uuid);
  SELECT * INTO b FROM execution_bundles WHERE tenant_id=q.tenant_id AND bundle_id=(j->>'bundle_id')::uuid;
  reason_:=evaluation_action_reason(b,snap,m,q.action); IF reason_<>'ALLOWED' THEN PERFORM fail(reason_); END IF;
 END IF;
 UPDATE evaluation_requests SET claimed_at=clock_timestamp() WHERE tenant_id=q.tenant_id AND request_id=id;
 RETURN jsonb_build_object('fresh',true,'action',q.action,'actor_id',q.actor_id,'job',j);
END$$;

-- Delegation preserves explicitly granted evaluation capabilities. Pairing
-- alone still starts with no client access and no evaluation entitlement.
CREATE OR REPLACE FUNCTION enrolled_agent_delegation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE client_ text;send_ boolean;docs_ boolean;BEGIN
 IF NOT EXISTS(SELECT FROM connected_agents WHERE tenant_id=NEW.tenant_id AND agent_id=NEW.principal_id AND status='ACTIVE') THEN RETURN NEW;END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended(NEW.tenant_id::text||'enrolled-membership',0)) THEN PERFORM fail('AGENT_CONFIGURATION_BUSY');END IF;
 PERFORM require_authority();
 IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=NEW.tenant_id AND principal_id=current_principal() AND principal_kind='HUMAN' AND role IN('owner','admin') AND revoked_at IS NULL) THEN PERFORM fail('POLICY_DENIED');END IF;
 SELECT body->>'client_id' INTO client_ FROM contract_revisions c JOIN roots r USING(tenant_id,root_id) WHERE c.tenant_id=NEW.tenant_id AND c.root_id=NEW.root_id AND c.revision=r.current_revision;
 send_:=EXISTS(SELECT FROM jsonb_array_elements(coalesce(NEW.scope_body->'allowed_actions','[]')) action WHERE action->>'name'='mail.send');
 docs_:=EXISTS(SELECT FROM jsonb_array_elements(coalesce(NEW.scope_body->'allowed_actions','[]')) action WHERE action->>'name' LIKE 'docs.%');
 UPDATE memberships SET entitlement=entitlement||jsonb_build_object('client_ids',(SELECT coalesce(jsonb_agg(DISTINCT value),'[]') FROM jsonb_array_elements(coalesce(entitlement->'client_ids','[]')||jsonb_build_array(client_))),
  'send',coalesce((entitlement->>'send')::boolean,false) OR send_,'docs',coalesce((entitlement->>'docs')::boolean,false) OR docs_),revision=revision+1
 WHERE tenant_id=NEW.tenant_id AND principal_id=NEW.principal_id AND role='agent' AND revoked_at IS NULL;
 RETURN NEW;
END$$;

CREATE FUNCTION evaluation_human_session() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships;BEGIN
 IF NOT pg_has_role(session_user,'steerarco_authority','member') THEN PERFORM fail('AUTHORITY_SERVICE_REQUIRED'); END IF;
 m:=gate(); IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer','viewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
END$$;
CREATE FUNCTION evaluation_agent_identity(hash_ text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE a connected_agents;BEGIN
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR hash_ !~ '^[0-9a-f]{64}$' THEN PERFORM fail('UNAUTHENTICATED'); END IF;
 SELECT * INTO a FROM connected_agents WHERE token_hash=hash_ AND status='ACTIVE';
 IF NOT FOUND OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=a.tenant_id AND principal_id=a.agent_id AND principal_kind='AGENT' AND role='agent' AND revoked_at IS NULL) THEN PERFORM fail('UNAUTHENTICATED'); END IF;
 -- Stop blocks new work in admission, not authenticated status/readback.
 RETURN jsonb_build_object('tenant_id',a.tenant_id,'principal_id',a.agent_id,'name',a.name,'kind','AGENT');
END$$;

REVOKE ALL ON FUNCTION evaluation_case(text),evaluation_index(text),evaluation_nominate(text,jsonb),evaluation_job(uuid),evaluation_create_job(text,jsonb),evaluation_request(text,uuid,text,jsonb),evaluation_claim(uuid),evaluation_action(text,uuid,text,jsonb),evaluation_human_session(),evaluation_agent_identity(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evaluation_case(text),evaluation_index(text),evaluation_job(uuid) TO steerarco_api,steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_nominate(text,jsonb),evaluation_request(text,uuid,text,jsonb),evaluation_action(text,uuid,text,jsonb) TO steerarco_api;
GRANT EXECUTE ON FUNCTION evaluation_create_job(text,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION evaluation_claim(uuid) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_human_session() TO steerarco_authority;
GRANT EXECUTE ON FUNCTION evaluation_agent_identity(text) TO steerarco_api;
INSERT INTO schema_migrations VALUES('035_evaluation_application',now());
COMMIT;
