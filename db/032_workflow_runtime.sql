-- Published meaning controls the real final-admission path, including direct
-- broker scheduling. Advancing a cursor is never a dispatch capability (C3).
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE workflow_runtime_policy (
 tenant_id uuid PRIMARY KEY REFERENCES tenants, compiler_digest digest256 NOT NULL,
 registry_digest digest256 NOT NULL, revision bigint NOT NULL CHECK(revision>0));
CREATE TABLE workflow_runs (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, workflow_digest digest256 NOT NULL,
 node_id text NOT NULL, state text NOT NULL DEFAULT 'RUNNING' CHECK(state IN('RUNNING','PAUSED','COMPLETED','FAILED')),
 revision bigint NOT NULL DEFAULT 1, observation_reads bigint NOT NULL DEFAULT 0,
 node_reads jsonb NOT NULL DEFAULT '{}', PRIMARY KEY(tenant_id,bundle_id),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles,
 FOREIGN KEY(tenant_id,workflow_digest) REFERENCES workflow_versions);
CREATE TABLE workflow_steps (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, revision bigint NOT NULL,
 node_id text NOT NULL, outcome text NOT NULL, actor_id uuid NOT NULL, evidence jsonb NOT NULL, evidence_digest digest256 NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,bundle_id,revision),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES workflow_runs);
CREATE TABLE workflow_inspections (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, node_id text NOT NULL,
 command_key text NOT NULL, result jsonb, lease_until timestamptz NOT NULL DEFAULT clock_timestamp()+interval '30 seconds',
 PRIMARY KEY(tenant_id,bundle_id,node_id),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES workflow_runs);
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['workflow_runtime_policy','workflow_runs','workflow_steps','workflow_inspections'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON workflow_steps FOR EACH ROW EXECUTE FUNCTION immutable_row();

CREATE FUNCTION workflow_configure(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships; cfg workflow_runtime_policy; old command_dedup; h text; result jsonb;BEGIN
 PERFORM require_authority(); m:=gate(true);
 IF m.role NOT IN('owner','admin') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['compiler_digest','registry_digest','expected_revision']
  OR (p-ARRAY['compiler_digest','registry_digest','expected_revision'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('workflow-configure',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||'workflow-configure',0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='workflow.configure' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN old.response_reference; END IF;
 SELECT * INTO cfg FROM workflow_runtime_policy WHERE tenant_id=current_tenant() FOR UPDATE;
 IF quantity(p->>'expected_revision')<>coalesce(cfg.revision,0) THEN PERFORM fail('VERSION_CHANGED'); END IF;
 INSERT INTO workflow_runtime_policy VALUES(current_tenant(),p->>'compiler_digest',p->>'registry_digest',1)
  ON CONFLICT(tenant_id) DO UPDATE SET compiler_digest=EXCLUDED.compiler_digest,registry_digest=EXCLUDED.registry_digest,revision=workflow_runtime_policy.revision+1
  RETURNING to_jsonb(workflow_runtime_policy.*) INTO result;
 PERFORM authority_audit('workflow.configure',key_,p);
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'workflow.configure',key_,h,result);
 RETURN result;
END$$;

CREATE FUNCTION require_workflow_version(b execution_bundles) RETURNS workflow_versions LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE v workflow_versions; cfg workflow_runtime_policy;BEGIN
 SELECT * INTO v FROM workflow_versions WHERE tenant_id=b.tenant_id AND digest=substring(b.body->>'workflow' FROM 11) FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('WORKFLOW_NOT_PUBLISHED'); END IF;
 IF EXISTS(SELECT FROM workflow_revocations WHERE tenant_id=b.tenant_id AND digest=v.digest) THEN PERFORM fail('WORKFLOW_REVOKED'); END IF;
 SELECT * INTO cfg FROM workflow_runtime_policy WHERE tenant_id=b.tenant_id FOR SHARE;
 IF cfg.tenant_id IS NULL OR cfg.compiler_digest<>v.compiler_digest OR cfg.registry_digest<>v.registry_digest THEN PERFORM fail('WORKFLOW_REPREPARATION_REQUIRED'); END IF;
 RETURN v;
END$$;

ALTER FUNCTION check_bundle_intent(execution_bundles) RENAME TO check_bundle_intent_pre_workflow;
REVOKE ALL ON FUNCTION check_bundle_intent_pre_workflow(execution_bundles) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION check_bundle_intent(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE v workflow_versions; copy_ execution_bundles:=b; i job_intent_confirmations;BEGIN
 IF b.body->>'workflow' LIKE 'published:%' THEN
  v:=require_workflow_version(b);
  SELECT * INTO i FROM job_intent_confirmations WHERE tenant_id=b.tenant_id AND root_id=b.root_id;
  IF i.template_id IS DISTINCT FROM v.template_id THEN PERFORM fail('INTENT_OBLIGATIONS_MISMATCH'); END IF;
  -- The immutable publication's independent reference selects the existing C2
  -- checker. Candidate-supplied goals never replace the case's reference.
  copy_.body:=jsonb_set(b.body,'{workflow}',to_jsonb(replace(v.template_id,'-v1','')));
 END IF;
 PERFORM check_bundle_intent_pre_workflow(copy_);
END$$;
CREATE FUNCTION workflow_run_create() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE v workflow_versions;BEGIN
 IF NEW.body->>'workflow' LIKE 'published:%' THEN
  v:=require_workflow_version(NEW);
  INSERT INTO workflow_runs(tenant_id,bundle_id,workflow_digest,node_id) VALUES(NEW.tenant_id,NEW.bundle_id,v.digest,v.program->>'entry');
 END IF; RETURN NEW;
END$$;
CREATE TRIGGER workflow_run AFTER INSERT ON execution_bundles FOR EACH ROW EXECUTE FUNCTION workflow_run_create();

CREATE FUNCTION workflow_node(w workflow_runs) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT n FROM workflow_versions v,jsonb_array_elements(v.program->'nodes') n
 WHERE v.tenant_id=w.tenant_id AND v.digest=w.workflow_digest AND n->>'id'=w.node_id
$$;
CREATE FUNCTION workflow_observation_limit(w workflow_runs) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT coalesce(sum(quantity(n->'config'->>'max_reads')),0)::bigint FROM workflow_versions v,jsonb_array_elements(v.program->'nodes') n
 WHERE v.tenant_id=w.tenant_id AND v.digest=w.workflow_digest AND n->'block'->>'name'='refund.observe'
$$;

CREATE FUNCTION workflow_capacity(b execution_bundles,costs jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE maximum_ jsonb; d text; used_ bigint;BEGIN
 SELECT compiled->'maximum_costs' INTO maximum_ FROM workflow_versions WHERE tenant_id=b.tenant_id AND digest=substring(b.body->>'workflow' FROM 11);
 FOREACH d IN ARRAY ARRAY['read_calls','attempt_calls','app_egress_bytes'] LOOP
  SELECT spent INTO used_ FROM budgets WHERE tenant_id=b.tenant_id AND scope_id=b.scope_id AND dimension=d;
  IF used_ IS NULL OR used_>quantity(maximum_->>d)-quantity(costs->>d) THEN PERFORM fail('WORKFLOW_BUDGET_EXCEEDED'); END IF;
 END LOOP;
END$$;

CREATE FUNCTION enforce_workflow_admission() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE b execution_bundles; w workflow_runs; n jsonb; role_ text;BEGIN
 IF OLD.attempt_count<>0 OR NEW.state<>'ATTEMPT_STARTED' THEN RETURN NEW; END IF;
 SELECT b_.* INTO b FROM execution_bundles b_ JOIN bundle_effects e USING(tenant_id,bundle_id)
  WHERE e.tenant_id=NEW.tenant_id AND e.operation_id=NEW.operation_id;
 IF b.bundle_id IS NULL OR b.body->>'workflow' NOT LIKE 'published:%' THEN RETURN NEW; END IF;
 PERFORM require_workflow_version(b);
 -- Base final admission already charged the mutation; its verification read
 -- is charged by C7 later in the same transaction, so include it here.
 PERFORM workflow_capacity(b,'{"read_calls":"1","attempt_calls":"1","app_egress_bytes":"256"}');
 SELECT * INTO w FROM workflow_runs WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
 SELECT role INTO role_ FROM bundle_effects WHERE tenant_id=b.tenant_id AND operation_id=NEW.operation_id;
 n:=workflow_node(w);
 IF w.state<>'RUNNING' OR n->'block'->>'name' IS DISTINCT FROM (CASE role_ WHEN 'refund' THEN 'refund.create' ELSE 'notice.send' END)
  THEN PERFORM fail('WORKFLOW_CURSOR_BLOCKED'); END IF;
 IF NOT EXISTS(SELECT FROM scopes s JOIN memberships m ON m.tenant_id=s.tenant_id AND m.principal_id=s.principal_id
  WHERE s.tenant_id=b.tenant_id AND s.scope_id=b.scope_id AND m.revoked_at IS NULL
  AND m.principal_kind IN('HUMAN','AGENT') AND m.entitlement->>'evaluation'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER workflow_admission BEFORE UPDATE ON operations FOR EACH ROW EXECUTE FUNCTION enforce_workflow_admission();

ALTER FUNCTION bundle_snapshot(uuid) RENAME TO bundle_snapshot_pre_workflow;
REVOKE ALL ON FUNCTION bundle_snapshot_pre_workflow(uuid) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE result jsonb; w workflow_runs;BEGIN
 result:=bundle_snapshot_pre_workflow(id);
 SELECT * INTO w FROM workflow_runs WHERE tenant_id=current_tenant() AND bundle_id=id;
 IF w.bundle_id IS NULL THEN RETURN result; END IF;
 RETURN result||jsonb_build_object('workflow_run',to_jsonb(w),'workflow_node',workflow_node(w),
  'workflow_policy',(SELECT to_jsonb(c) FROM workflow_runtime_policy c WHERE tenant_id=w.tenant_id),
  'workflow_version',(SELECT jsonb_build_object('digest',v.digest,'compiler_digest',v.compiler_digest,'registry_digest',v.registry_digest,
   'diagram',v.compiled->'diagram','front_panel',v.compiled->'front_panel','revoked',EXISTS(SELECT FROM workflow_revocations r WHERE r.tenant_id=v.tenant_id AND r.digest=v.digest))
   FROM workflow_versions v WHERE tenant_id=w.tenant_id AND digest=w.workflow_digest),
  'workflow_observation_limit',workflow_observation_limit(w)::text,
  'workflow_steps',(SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY revision),'[]') FROM workflow_steps s WHERE tenant_id=w.tenant_id AND bundle_id=id));
END$$;

ALTER FUNCTION bundle_command(text,text,jsonb) RENAME TO bundle_command_pre_workflow;
REVOKE ALL ON FUNCTION bundle_command_pre_workflow(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); b execution_bundles; w workflow_runs; o operations; v workflow_versions; n jsonb;
 old command_dedup; h text; result jsonb;BEGIN
 -- Same command identity as C3/C7: installed implementation claims are not part
 -- of the immutable admitted request and cannot turn replay into a fresh permit.
 IF route_ IN('admit','observation_admit') THEN
  PERFORM bundle_broker();
  SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
  IF b.body->>'workflow' LIKE 'published:%' THEN
   PERFORM lock_chain(t,b.root_id,b.scope_id);
   SELECT * INTO w FROM workflow_runs WHERE tenant_id=t AND bundle_id=b.bundle_id;
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid;
   IF route_='admit' AND o.attempt_count=0 THEN
    v:=require_workflow_version(b);
    IF p->>'compiler_digest' IS DISTINCT FROM v.compiler_digest OR p->>'registry_digest' IS DISTINCT FROM v.registry_digest THEN PERFORM fail('WORKFLOW_REPREPARATION_REQUIRED'); END IF;
    PERFORM workflow_capacity(b,jsonb_build_object('read_calls','1','attempt_calls','2','app_egress_bytes',(o.request_bytes+256)::text));
   ELSIF route_='observation_admit' THEN
    IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT EXISTS(SELECT FROM bundle_effects WHERE tenant_id=t AND bundle_id=b.bundle_id AND operation_id=o.operation_id AND role='refund')
     OR o.attempt_count<>1 OR p->>'verifier_digest' IS DISTINCT FROM o.manifest->'request'->>'verifier_digest' THEN PERFORM fail('OBSERVATION_DENIED'); END IF;
    h:=kernel_semantic_digest('bundle-command',p);
    SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='bundle.observation_admit' AND command_key=key_;
    IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN jsonb_build_object('admitted',false); END IF;
    n:=workflow_node(w);
    IF w.observation_reads>=workflow_observation_limit(w) OR (n->'block'->>'name'='refund.observe' AND coalesce((w.node_reads->>w.node_id)::bigint,0)>=quantity(n->'config'->>'max_reads')) THEN PERFORM fail('OBSERVATION_LIMIT'); END IF;
    PERFORM workflow_capacity(b,'{"read_calls":"1","attempt_calls":"1","app_egress_bytes":"256"}');
    PERFORM ledger_charge(t,b.scope_id,'read_calls',1);
    PERFORM ledger_charge(t,b.scope_id,'attempt_calls',1);
    PERFORM ledger_charge(t,b.scope_id,'app_egress_bytes',256);
    UPDATE workflow_runs SET observation_reads=observation_reads+1,
     node_reads=jsonb_set(node_reads,ARRAY[node_id],to_jsonb(coalesce((node_reads->>node_id)::bigint,0)+1)) WHERE tenant_id=t AND bundle_id=b.bundle_id;
    PERFORM append_event(t,b.root_id,'bundle.observation_admitted',jsonb_build_object('operation_id',o.operation_id,'workflow_node',w.node_id));
    result:=jsonb_build_object('admitted',true);
    INSERT INTO command_dedup VALUES(t,current_principal(),'bundle.observation_admit',key_,h,result);
    RETURN result;
   END IF;
  END IF;
 END IF;
 RETURN bundle_command_pre_workflow(route_,key_,p-ARRAY['compiler_digest','registry_digest']);
END$$;

-- Broker-only deterministic steps derive branches from durable kernel facts.
-- Client/model-supplied outcomes are not accepted. Cursor revision is a CAS.
CREATE FUNCTION workflow_step(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); b execution_bundles; w workflow_runs; n jsonb; name_ text; outcome_ text; next_ text;
 o operations; processing_ bundle_processing; inspection_ workflow_inspections; h text; old command_dedup; result jsonb; evidence_ jsonb; m memberships;BEGIN
 IF route_ IN('resume','decline') THEN
  m:=gate();
  IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.principal_kind NOT IN('HUMAN','AGENT') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 ELSE PERFORM bundle_broker(); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['bundle_id','expected_revision']
  OR (p-ARRAY['bundle_id','expected_revision','observed'])<>'{}' OR (route_<>'inspect_record' AND p ? 'observed') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
 IF b.bundle_id IS NULL OR NOT can_read_root(b.root_id) THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM lock_chain(t,b.root_id,b.scope_id);
 SELECT * INTO w FROM workflow_runs WHERE tenant_id=t AND bundle_id=b.bundle_id FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 h:=kernel_semantic_digest('workflow-step-'||route_,p);
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='workflow.'||route_ AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN jsonb_build_object('fresh',false,'run',(SELECT to_jsonb(x) FROM workflow_runs x WHERE tenant_id=t AND bundle_id=b.bundle_id));
 END IF;
 IF quantity(p->>'expected_revision')<>w.revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
 n:=workflow_node(w); name_:=n->'block'->>'name';
 IF route_='resume' THEN
  IF w.state<>'PAUSED' OR n->'config'->>'resume' IS NULL THEN PERFORM fail('UNSAFE_RESUME_POINT'); END IF;
  next_:=n->'config'->>'resume';
  IF w.observation_reads>=workflow_observation_limit(w) THEN PERFORM fail('OBSERVATION_LIMIT'); END IF;
  UPDATE workflow_runs SET state='RUNNING',node_id=next_,revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id;
  outcome_:='resume_observation';
 ELSIF route_='decline' THEN
  IF w.state<>'RUNNING' OR name_<>'approval.exact' OR m.principal_kind<>'HUMAN' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
  IF m.role<>'admin' AND NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=b.root_id AND owner_id=current_principal()) THEN PERFORM fail('POLICY_DENIED'); END IF;
  next_:=n->'outcomes'->>'declined'; outcome_:='declined';
  UPDATE workflow_runs SET node_id=next_,revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id;
 ELSIF route_ IN('inspect_admit','inspect_record') THEN
  IF w.state<>'RUNNING' OR name_<>'payment.inspect' THEN PERFORM fail('WORKFLOW_CURSOR_BLOCKED'); END IF;
  IF route_='inspect_admit' THEN
   PERFORM bundle_gate(b,false);
   IF EXISTS(SELECT FROM workflow_inspections WHERE tenant_id=t AND bundle_id=b.bundle_id AND node_id=w.node_id) THEN
    RETURN jsonb_build_object('fresh',false,'run',to_jsonb(w));
   END IF;
   PERFORM workflow_capacity(b,'{"read_calls":"1","attempt_calls":"1","app_egress_bytes":"256"}');
   PERFORM ledger_charge(t,b.scope_id,'read_calls',1);
   PERFORM ledger_charge(t,b.scope_id,'attempt_calls',1);
   PERFORM ledger_charge(t,b.scope_id,'app_egress_bytes',256);
   INSERT INTO workflow_inspections(tenant_id,bundle_id,node_id,command_key) VALUES(t,b.bundle_id,w.node_id,key_);
  ELSE
   SELECT * INTO inspection_ FROM workflow_inspections WHERE tenant_id=t AND bundle_id=b.bundle_id AND node_id=w.node_id FOR UPDATE;
   IF NOT FOUND OR inspection_.result IS NOT NULL THEN PERFORM fail('INSPECTION_NOT_ADMITTED'); END IF;
   IF p->'observed' IS NOT NULL AND p->'observed'<>'null' THEN
    IF NOT (p->'observed'->'account_aliases') ? (b.body->'context'->>'account')
     OR NOT (p->'observed'->'charge_aliases') ? (b.body->'context'->>'charge')
     OR p->'observed'->>'environment' IS DISTINCT FROM b.body->'context'->>'environment' THEN PERFORM fail('OBSERVATION_BINDING_MISMATCH'); END IF;
    PERFORM payment_resolution_record(p->'observed');
    PERFORM payment_identity(t,b.body->'context');
   END IF;
   UPDATE workflow_inspections SET result=coalesce(p->'observed','null') WHERE tenant_id=t AND bundle_id=b.bundle_id AND node_id=w.node_id;
  END IF;
  result:=jsonb_build_object('fresh',true,'run',to_jsonb(w));
  INSERT INTO command_dedup VALUES(t,current_principal(),'workflow.'||route_,key_,h,result);
  RETURN result;
 ELSIF route_='advance' THEN
  IF w.state<>'RUNNING' THEN RETURN jsonb_build_object('fresh',false,'run',to_jsonb(w)); END IF;
  SELECT * INTO processing_ FROM bundle_processing WHERE tenant_id=t AND bundle_id=b.bundle_id;
  IF name_='case.confirm' THEN PERFORM check_bundle_intent(b); outcome_:='confirmed';
  ELSIF name_='payment.inspect' THEN
   SELECT * INTO inspection_ FROM workflow_inspections WHERE tenant_id=t AND bundle_id=b.bundle_id AND node_id=w.node_id;
   IF NOT FOUND THEN PERFORM fail('INSPECTION_NOT_ADMITTED'); END IF;
   IF inspection_.result IS NULL AND inspection_.lease_until>clock_timestamp() THEN PERFORM fail('INSPECTION_PENDING'); END IF;
   outcome_:=CASE WHEN inspection_.result IS NULL OR inspection_.result='null' THEN 'unknown' ELSE 'done' END;
   IF outcome_='done' THEN PERFORM payment_identity(t,b.body->'context'); END IF;
  ELSIF name_='policy.amount_at_most' THEN
   outcome_:=CASE WHEN quantity(b.body->'context'->>'amount_minor')<=quantity(n->'config'->>'maximum_minor') THEN 'allowed' ELSE 'denied' END;
  ELSIF name_ IN('notice.render','bundle.prepare','bundle.prepare_notice','content.note') THEN outcome_:='done';
  ELSIF name_='approval.exact' THEN
   PERFORM bundle_gate(b);
   IF EXISTS(SELECT FROM bundle_effects e JOIN operations o_ USING(tenant_id,operation_id) WHERE e.tenant_id=t AND e.bundle_id=b.bundle_id AND o_.state<>'RESERVED') THEN PERFORM fail('RESERVATION_REQUIRED'); END IF;
   outcome_:='approved';
  ELSIF name_ IN('refund.create','notice.send') THEN
   SELECT o_.* INTO o FROM bundle_effects e JOIN operations o_ USING(tenant_id,operation_id)
    WHERE e.tenant_id=t AND e.bundle_id=b.bundle_id AND e.role=CASE name_ WHEN 'refund.create' THEN 'refund' ELSE 'notice' END;
   outcome_:=CASE WHEN o.state='SUCCEEDED' THEN 'done' WHEN o.state='FAILED_NO_EFFECT' THEN 'no_effect' WHEN o.attempt_count=1 THEN 'unknown' ELSE NULL END;
   IF outcome_ IS NULL THEN PERFORM fail('EFFECT_NOT_OBSERVED'); END IF;
  ELSIF name_='refund.observe' THEN
   IF w.observation_reads=0 AND processing_.state<>'ISSUED' THEN PERFORM fail('INSPECTION_NOT_ADMITTED'); END IF;
   outcome_:=CASE processing_.state WHEN 'ISSUED' THEN 'issued' WHEN 'PENDING' THEN 'pending' WHEN 'FAILED' THEN 'failed' ELSE 'unknown' END;
  ELSIF name_='terminal.success' THEN
   IF processing_.state<>'ISSUED' OR processing_.incident OR EXISTS(SELECT FROM bundle_effects e JOIN operations o_ USING(tenant_id,operation_id) WHERE e.tenant_id=t AND e.bundle_id=b.bundle_id AND o_.state<>'SUCCEEDED') THEN PERFORM fail('UNOBSERVED_SUCCESS_PREDICATE'); END IF;
   UPDATE workflow_runs SET state='COMPLETED',revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id; outcome_:='completed';
  ELSIF name_='terminal.failed' THEN
   FOR o IN SELECT o_.* FROM bundle_effects e JOIN operations o_ USING(tenant_id,operation_id) WHERE e.tenant_id=t AND e.bundle_id=b.bundle_id AND o_.attempt_count=0 AND o_.state IN('PROPOSED','RESERVED') ORDER BY e.ordinal LOOP
    PERFORM ledger_settle(t,o.operation_id,NULL,false);
    UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=o.operation_id;
   END LOOP;
   UPDATE workflow_runs SET state='FAILED',revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id; outcome_:='failed';
  ELSIF name_='terminal.pause' THEN
   UPDATE workflow_runs SET state='PAUSED',revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id; outcome_:='paused';
  ELSE PERFORM fail('UNREVIEWED_BLOCK'); END IF;
  IF name_ NOT LIKE 'terminal.%' THEN
   next_:=n->'outcomes'->>outcome_;
   IF next_ IS NULL THEN PERFORM fail('MISSING_OUTCOME_HANDLER'); END IF;
   UPDATE workflow_runs SET node_id=next_,revision=revision+1 WHERE tenant_id=t AND bundle_id=b.bundle_id;
  END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 evidence_:=jsonb_build_object('bundle_digest',b.digest,'workflow_digest',w.workflow_digest,'node_id',w.node_id,'revision',w.revision::text,
  'processing',processing_.state,'observation_sequence',processing_.observation_sequence::text,'operation_id',o.operation_id,
  'operation_state',o.state,'attempt_count',o.attempt_count::text,'request_digest',o.request_digest,'outcome',outcome_);
 INSERT INTO workflow_steps(tenant_id,bundle_id,revision,node_id,outcome,actor_id,evidence,evidence_digest)
  VALUES(t,b.bundle_id,w.revision,w.node_id,outcome_,current_principal(),evidence_,kernel_semantic_digest('workflow-step-evidence',evidence_));
 PERFORM append_event(t,b.root_id,'workflow.'||outcome_,jsonb_build_object('node_id',w.node_id,'revision',w.revision::text,'actor_id',current_principal()));
 result:=jsonb_build_object('fresh',true,'run',(SELECT to_jsonb(x) FROM workflow_runs x WHERE tenant_id=t AND bundle_id=b.bundle_id));
 INSERT INTO command_dedup VALUES(t,current_principal(),'workflow.'||route_,key_,h,result);
 RETURN result;
END$$;

REVOKE ALL ON FUNCTION workflow_configure(text,jsonb),require_workflow_version(execution_bundles),check_bundle_intent(execution_bundles),workflow_run_create(),
 workflow_node(workflow_runs),workflow_observation_limit(workflow_runs),workflow_capacity(execution_bundles,jsonb),enforce_workflow_admission(),bundle_snapshot(uuid),bundle_command(text,text,jsonb),workflow_step(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workflow_configure(text,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION bundle_snapshot(uuid),bundle_command(text,text,jsonb),workflow_step(text,text,jsonb) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('032_workflow_runtime',now());
COMMIT;
