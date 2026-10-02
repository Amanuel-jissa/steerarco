-- Persist the fixed M1 execution model and enforce its confirmed bounds/evidence.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE FUNCTION evidence_current(t uuid,id uuid,visited uuid[] DEFAULT '{}') RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE e evidence;dep jsonb;BEGIN
 IF id=ANY(visited) OR cardinality(visited)>=96 THEN RETURN false; END IF;
 SELECT * INTO e FROM evidence WHERE tenant_id=t AND evidence_id=id FOR SHARE;
 IF NOT FOUND OR e.invalidated_at IS NOT NULL OR e.expires_at<=clock_timestamp() THEN RETURN false;END IF;
 FOR dep IN SELECT * FROM jsonb_array_elements(coalesce(e.body->'dependencies','[]')) LOOP
  IF NOT evidence_current(t,(dep#>>'{}')::uuid,array_append(visited,id)) THEN RETURN false; END IF;
 END LOOP;RETURN true;
END $$;
CREATE FUNCTION guard_root_node_bound() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$
DECLARE cap bigint; future_nodes bigint; credit bigint:=0;BEGIN
 SELECT least(128,quantity(c.body->'limits'->>'max_nodes')) INTO cap FROM roots r JOIN contract_revisions c ON(c.tenant_id=r.tenant_id AND c.root_id=r.root_id AND c.revision=r.current_revision) WHERE r.tenant_id=NEW.tenant_id AND r.root_id=NEW.root_id;
 SELECT count(*) INTO future_nodes FROM obligations WHERE tenant_id=NEW.tenant_id AND root_id=NEW.root_id AND restore_operation_id IS NULL AND state IN('PREPARED','ACTIVE','RESTORING','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED');
 IF NEW.mode='RECOVERY' AND EXISTS(SELECT FROM obligations WHERE tenant_id=NEW.tenant_id AND root_id=NEW.root_id AND obligation_id=(NEW.binding->>'obligation_id')::uuid AND restore_operation_id IS NULL AND state IN('ACTIVE','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED')) THEN credit:=1; END IF;
 IF cap IS NULL OR (SELECT count(*) FROM operations WHERE tenant_id=NEW.tenant_id AND root_id=NEW.root_id)+future_nodes-credit>=cap THEN PERFORM fail('NODE_LIMIT'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER root_node_bound BEFORE INSERT ON operations FOR EACH ROW EXECUTE FUNCTION guard_root_node_bound();
CREATE FUNCTION guard_restore_node_capacity() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$DECLARE cap bigint; BEGIN
 SELECT least(128,quantity(c.body->'limits'->>'max_nodes')) INTO cap FROM roots r JOIN contract_revisions c ON(c.tenant_id=r.tenant_id AND c.root_id=r.root_id AND c.revision=r.current_revision) WHERE r.tenant_id=NEW.tenant_id AND r.root_id=NEW.root_id;
 IF cap IS NULL OR (SELECT count(*) FROM operations WHERE tenant_id=NEW.tenant_id AND root_id=NEW.root_id)+(SELECT count(*) FROM obligations WHERE tenant_id=NEW.tenant_id AND root_id=NEW.root_id AND restore_operation_id IS NULL AND state IN('PREPARED','ACTIVE','RESTORING','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED'))>=cap THEN PERFORM fail('NODE_LIMIT'); END IF;RETURN NEW;
END $$;
CREATE TRIGGER restore_node_capacity BEFORE INSERT ON obligations FOR EACH ROW EXECUTE FUNCTION guard_restore_node_capacity();
REVOKE ALL ON FUNCTION guard_restore_node_capacity() FROM PUBLIC;

CREATE FUNCTION record_fixed_validation(t uuid,id uuid,report jsonb,concrete boolean) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE o operations; digest_ text;BEGIN
 SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=id;digest_:=kernel_semantic_digest('ir',o.plan->'ir');
 IF report IS NULL OR report->>'valid' IS DISTINCT FROM 'true' OR report->>'semantic_digest' IS DISTINCT FROM digest_ OR (concrete AND report->>'concrete' IS DISTINCT FROM 'true') OR NOT(report->'node_order' @> jsonb_build_array(o.node_id::text)) THEN PERFORM fail('INVALID_PLAN'); END IF;
 INSERT INTO validation_reports VALUES(t,gen_random_uuid(),digest_,CASE WHEN concrete THEN 'VALID' ELSE 'CONDITIONAL' END,kernel_semantic_digest('validation-input',jsonb_build_object('operation_binding',o.binding,'evidence_manifest',o.plan->'evidence_manifest')),report);
END $$;
CREATE FUNCTION persist_fixed_plan(t uuid,id uuid,p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE ir jsonb:=p->'plan'->'ir';pkg jsonb:=p->'plan'; sem text;BEGIN
 -- Database-only ledger fixtures do not schedule a graph or call a provider.
 IF ir IS NULL THEN RETURN; END IF;
 IF jsonb_array_length(ir->'nodes')<>1 OR ir->'nodes'->0->>'node_id' IS DISTINCT FROM p->>'node_id' OR ir->>'tenant_id' IS DISTINCT FROM t::text OR ir->>'root_id' IS DISTINCT FROM p->>'root_id' OR ir->>'contract_revision' IS DISTINCT FROM p->>'contract_revision' THEN PERFORM fail('INVALID_PLAN'); END IF;
 IF kernel_semantic_digest('domain',pkg->'domain') IS DISTINCT FROM ir->>'domain_digest' OR kernel_semantic_digest('evidence-manifest',pkg->'evidence_manifest') IS DISTINCT FROM ir->>'evidence_digest' THEN PERFORM fail('INVALID_PLAN'); END IF;
 sem:=kernel_semantic_digest('ir',ir);
 INSERT INTO domain_versions VALUES(t,ir->>'domain_digest',pkg->'domain'->>'name',pkg->'domain'->>'version',pkg->'domain',true,false) ON CONFLICT DO NOTHING;
 INSERT INTO evidence_manifests VALUES(t,(p->>'root_id')::uuid,ir->>'evidence_digest',pkg->'evidence_manifest') ON CONFLICT DO NOTHING;
 INSERT INTO semantic_manifests VALUES(t,(p->>'root_id')::uuid,(ir->>'plan_id')::uuid,quantity(ir->>'revision'),sem,quantity(p->>'contract_revision'),ir->>'domain_digest',ir->>'evidence_digest',ir);
 INSERT INTO node_executions VALUES(t,coalesce((p->>'run_id')::uuid,(p->>'root_id')::uuid),(ir->>'plan_id')::uuid,quantity(ir->>'revision'),(p->>'node_id')::uuid,'WAITING_REVIEW',id,'APPROVAL_REQUIRED','{}');
 PERFORM record_fixed_validation(t,id,p->'validation_report',false);
END $$;
CREATE FUNCTION project_fixed_node() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 UPDATE node_executions SET state=CASE NEW.state WHEN 'PROPOSED' THEN 'WAITING_REVIEW' WHEN 'RESERVED' THEN 'RESERVED' WHEN 'DISPATCH_COMMITTED' THEN 'COMMITTED' WHEN 'ATTEMPT_STARTED' THEN 'IN_FLIGHT' WHEN 'SUCCEEDED' THEN 'SUCCEEDED' WHEN 'FAILED_NO_EFFECT' THEN 'FAILED_NO_EFFECT' WHEN 'OUTCOME_UNKNOWN' THEN 'UNKNOWN' WHEN 'CANCELLED_NO_ATTEMPT' THEN 'CANCELLED' ELSE 'UNKNOWN' END,reason_code=CASE WHEN NEW.state IN('OUTCOME_UNKNOWN','CONSERVATIVE_SPENT') THEN 'OUTCOME_UNKNOWN' ELSE NULL END WHERE tenant_id=NEW.tenant_id AND operation_id=NEW.operation_id;
 RETURN NEW;
END $$;
CREATE TRIGGER fixed_node_projection AFTER UPDATE OF state ON operations FOR EACH ROW EXECUTE FUNCTION project_fixed_node();
CREATE FUNCTION guard_fixed_node_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 IF (to_jsonb(NEW)-ARRAY['state','reason_code','output_bindings']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','reason_code','output_bindings']) THEN PERFORM fail('IMMUTABLE_RECORD'); END IF;
 IF NEW.state<>OLD.state AND NOT (
 (OLD.state='WAITING_REVIEW' AND NEW.state IN('READY','BLOCKED','CANCELLED')) OR
 (OLD.state='READY' AND NEW.state IN('AUTHORIZING','CANCELLED')) OR
 (OLD.state='AUTHORIZING' AND NEW.state IN('RESERVED','CANCELLED')) OR
 (OLD.state='RESERVED' AND NEW.state IN('COMMITTED','CANCELLED')) OR
 (OLD.state='COMMITTED' AND NEW.state IN('IN_FLIGHT','CANCELLED')) OR
 (OLD.state='IN_FLIGHT' AND NEW.state IN('SUCCEEDED','FAILED_NO_EFFECT','UNKNOWN')) OR
 (OLD.state='UNKNOWN' AND NEW.state IN('IN_FLIGHT','SUCCEEDED','FAILED_NO_EFFECT')) OR
 (OLD.state='BLOCKED' AND NEW.state='CANCELLED')
 ) THEN PERFORM fail('INVALID_NODE_TRANSITION'); END IF;RETURN NEW;
END $$;
CREATE TRIGGER fixed_node_transition BEFORE UPDATE ON node_executions FOR EACH ROW EXECUTE FUNCTION guard_fixed_node_transition();
REVOKE ALL ON FUNCTION guard_fixed_node_transition() FROM PUBLIC;
CREATE TRIGGER immutable_semantic BEFORE UPDATE OR DELETE ON semantic_manifests FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER immutable_evidence_manifest BEFORE UPDATE OR DELETE ON evidence_manifests FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER immutable_validation BEFORE UPDATE OR DELETE ON validation_reports FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE OR REPLACE FUNCTION kernel_command(route text,command_key text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE er jsonb; t uuid:=current_tenant(); actor uuid:=current_principal(); m memberships; r roots; o operations; a approvals; rv review_challenges; b budgets; parent scopes;
 id uuid; sid uuid; opid uuid; tid uuid; n bigint; d text; q bigint; response jsonb; old command_dedup; request_hash text; rec record; outcome operation_state; cfg connector_configs;
BEGIN
 m:=gate();
 IF route NOT IN('attempt','finish','recover','resource') AND NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF command_key IS NULL OR command_key !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 request_hash:=encode(sha256(convert_to(p::text,'UTF8')),'hex');
 -- Transaction-level dedup mutex has rank zero: no command acquires it after entity locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||route||command_key,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND command_dedup.route=kernel_command.route AND command_dedup.command_key=kernel_command.command_key;
 IF FOUND THEN
  IF old.request_digest<>request_hash THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN old.response_reference;
 END IF;
 IF m.role='viewer' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF route='draft' THEN
  id:=(p->>'root_id')::uuid;sid:=(p->>'scope_id')::uuid;
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') OR NOT (m.entitlement->'client_ids' @> jsonb_build_array(p->'contract'->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p->'budgets' IS DISTINCT FROM p->'contract'->'budgets' OR p->>'root_id' IS DISTINCT FROM p->'contract'->>'root_id' OR p->'contract'->>'tenant_id' IS DISTINCT FROM t::text OR p->'contract'->>'owner_id' IS DISTINCT FROM actor::text OR p->>'deadline' IS DISTINCT FROM p->'contract'->>'deadline' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF kernel_semantic_digest('task',p->'contract') IS DISTINCT FROM p->>'contract_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF (p->>'deadline')::timestamptz<=clock_timestamp() THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  INSERT INTO roots(tenant_id,root_id,owner_id,current_revision,root_scope_id,lifecycle,outcome,deadline,allowed_slots,fixture_config)
  VALUES(t,id,actor,1,sid,'DRAFT','UNDECIDED',(p->>'deadline')::timestamptz,coalesce(ARRAY(SELECT jsonb_array_elements_text(p->'allowed_slots')),ARRAY['invoice-send-primary']),coalesce(p->'fixture_config','{}'));
  INSERT INTO contract_revisions VALUES(t,id,1,p->'contract',(p->>'contract_digest')::digest256,now());
  INSERT INTO scopes VALUES(t,id,sid,NULL,0,actor,coalesce(p->'contract'->'scope','{}'),NULL);
  FOREACH d IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP
   q:=quantity(p->'budgets'->>d);INSERT INTO budgets(tenant_id,scope_id,dimension,approved) VALUES(t,sid,d,q);
  END LOOP;
  PERFORM append_event(t,id,'task.drafted','{}');response:=jsonb_build_object('root_id',id,'scope_id',sid,'revision','1','state','DRAFT');
 ELSIF route IN('confirm','cancel','delegate','amend_budget','revoke_scope','pause','resume','read') THEN
  id:=(p->>'root_id')::uuid;SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;PERFORM lock_chain(t,id,r.root_scope_id);
  SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF r.owner_id<>actor AND m.role<>'admin' THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p ? 'expected_revision' AND quantity(p->>'expected_revision')<>r.current_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF route='confirm' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF r.lifecycle<>'DRAFT' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF NOT EXISTS(SELECT FROM contract_revisions WHERE tenant_id=t AND root_id=id AND revision=r.current_revision AND digest=p->>'contract_digest') THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   INSERT INTO confirmations VALUES(t,id,r.current_revision,actor,p->>'challenge_digest',p->>'contract_digest',clock_timestamp());
   UPDATE roots SET lifecycle='CONFIRMED' WHERE tenant_id=t AND root_id=id;
  ELSIF route='delegate' THEN
   SELECT * INTO parent FROM scopes WHERE tenant_id=t AND root_id=id AND scope_id=(p->>'parent_scope_id')::uuid;
   IF NOT FOUND OR parent.depth>=least(4,quantity((SELECT body->'limits'->>'max_depth' FROM contract_revisions WHERE tenant_id=t AND root_id=id AND revision=r.current_revision))) OR parent.revoked_at IS NOT NULL THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF (SELECT count(*) FROM scopes WHERE tenant_id=t AND root_id=id)>=1+least(16,quantity((SELECT body->'limits'->>'max_leaves' FROM contract_revisions WHERE tenant_id=t AND root_id=id AND revision=r.current_revision))) THEN PERFORM fail('SCOPE_LIMIT'); END IF;
   IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=(p->>'principal_id')::uuid AND revoked_at IS NULL) THEN PERFORM fail('POLICY_DENIED'); END IF;
   -- Phase1 only equal or narrower explicit JSON object scopes; no new authority keys.
   IF NOT parent.scope_body @> coalesce(p->'scope','{}') THEN PERFORM fail('POLICY_DENIED'); END IF;
   sid:=(p->>'scope_id')::uuid;INSERT INTO scopes VALUES(t,id,sid,parent.scope_id,parent.depth+1,(p->>'principal_id')::uuid,p->'scope',NULL);
   FOREACH d IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP
    q:=quantity(p->'budgets'->>d);SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=parent.scope_id AND dimension=d;
    IF q>b.approved THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
    INSERT INTO budgets(tenant_id,scope_id,dimension,approved) VALUES(t,sid,d,q);
   END LOOP;
  ELSIF route='amend_budget' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   sid:=(p->>'scope_id')::uuid;d:=p->>'dimension';q:=quantity(p->>'approved');
   SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=sid AND dimension=d;
   IF NOT FOUND OR NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND root_id=id AND scope_id=sid) THEN PERFORM fail('NOT_FOUND'); END IF;
   IF q<b.spent OR b.held>q-b.spent THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
   -- Conservative Phase1 accepts reductions only; authority expansion requires semantic amendment workflow.
   IF q>b.approved THEN PERFORM fail('AMENDMENT_REVIEW_REQUIRED'); END IF;
   UPDATE budgets SET approved=q,revision=revision+1 WHERE tenant_id=t AND scope_id=sid AND dimension=d;
  ELSIF route='revoke_scope' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   UPDATE scopes SET revoked_at=clock_timestamp() WHERE tenant_id=t AND root_id=id AND scope_id=(p->>'scope_id')::uuid;
  ELSIF route='cancel' THEN
   UPDATE roots SET lifecycle='STOP_REQUESTED',outcome='CANCELLED' WHERE tenant_id=t AND root_id=id;
   FOR o IN SELECT * FROM operations WHERE tenant_id=t AND root_id=id ORDER BY operation_id FOR UPDATE LOOP
    IF o.attempt_count=0 AND o.state IN('PROPOSED','RESERVED','DISPATCH_COMMITTED') THEN
     PERFORM ledger_settle(t,o.operation_id,NULL,false);
     UPDATE operations SET state='CANCELLED_NO_ATTEMPT',fence=fence+1 WHERE tenant_id=t AND operation_id=o.operation_id;
     UPDATE tickets SET state='REVOKED' WHERE tenant_id=t AND operation_id=o.operation_id AND state='UNUSED';
    END IF;
   END LOOP;
  ELSIF route='read' THEN
   IF NOT coalesce((m.entitlement->>'send')::boolean,false) THEN PERFORM fail('POLICY_DENIED'); END IF;
   PERFORM ledger_charge(t,r.root_scope_id,'read_calls',1);
  ELSIF route='pause' THEN
   IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR r.outcome<>'UNDECIDED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   UPDATE roots SET lifecycle='PAUSED_EVIDENCE' WHERE tenant_id=t AND root_id=id;
  ELSE
   IF r.lifecycle NOT IN('PAUSED_REVIEW','PAUSED_EVIDENCE') OR r.outcome<>'UNDECIDED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   UPDATE roots SET lifecycle='CONFIRMED' WHERE tenant_id=t AND root_id=id;
  END IF;
  PERFORM append_event(t,id,'task.'||route,jsonb_build_object('actor_id',actor));response:=jsonb_build_object('root_id',id,'revision',r.current_revision::text);
 ELSIF route='resource' THEN
  PERFORM require_service();IF NOT (pg_has_role(session_user,'steerarco_writer','member') OR pg_has_role(session_user,'steerarco_recovery','member')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  id:=(p->>'resource_id')::uuid;
  INSERT INTO dependency_resources(tenant_id,resource_id,kind,storage_generation,storage_locator,digest,byte_length,verified_at) VALUES(t,id,p->>'kind',(p->>'storage_generation')::uuid,p->>'storage_locator',p->>'digest',quantity(p->>'byte_length'),clock_timestamp());
  response:=jsonb_build_object('resource_id',id);
 ELSIF route='propose' THEN
  id:=(p->>'root_id')::uuid;sid:=(p->>'scope_id')::uuid;opid:=(p->>'operation_id')::uuid;
  PERFORM lock_chain(t,id,sid);SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF r.owner_id<>actor AND m.role<>'admin' AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=sid AND principal_id=actor) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR NOT (p->>'slot_name'=ANY(r.allowed_slots)) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF kernel_semantic_digest('operation-binding',p->'binding') IS DISTINCT FROM p->>'binding_digest' OR kernel_semantic_digest('message',(p->'manifest')-'_fixture_config') IS DISTINCT FROM p->'binding'->>'manifest_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF kernel_semantic_digest('request',jsonb_build_object('method','POST','endpoint','fixture://provider/emails','adapter',p->'plan'->'action'->'adapter','adapter_config_digest',p->>'adapter_config_digest','sender_identity_id',p->'manifest'->>'sender_identity_id','body_sha256',p->'binding'->'payload'->>'sha256')) IS DISTINCT FROM p->>'request_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF p->'binding'->>'tenant_id' IS DISTINCT FROM t::text OR p->'binding'->>'mode'<>'FORWARD' OR p->'binding'->>'effect_slot' IS DISTINCT FROM p->>'slot_name' OR p->'binding'->'action'->>'digest' IS DISTINCT FROM p->>'action_digest' OR p->'binding'->'payload'->>'blob_id' IS DISTINCT FROM p->>'payload_resource_id' OR p->'binding'->'payload'->>'byte_length' IS DISTINCT FROM p->>'request_bytes' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  FOREACH d IN ARRAY ARRAY['root_id','scope_id','operation_id','node_id','generation','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key'] LOOP
   IF p->'binding'->>d IS DISTINCT FROM p->>d THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  END LOOP;
  IF p->'manifest'->>'tenant_id' IS DISTINCT FROM t::text OR p->'manifest'->>'root_id' IS DISTINCT FROM id::text THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=sid AND scope_body->'to'=p->'manifest'->'to' AND scope_body->'cc'=p->'manifest'->'cc' AND scope_body->'bcc'=p->'manifest'->'bcc' AND scope_body->'client_ids' @> jsonb_build_array(p->'source_versions'->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF jsonb_array_length(p->'manifest'->'to')<>1 OR p->'manifest'->'cc'<>'[]'::jsonb OR p->'manifest'->'bcc'<>'[]'::jsonb OR p->'manifest'->'headers'<>'{}'::jsonb OR p->'manifest'->>'sender_mailbox'<>'accounts@example.test' THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF NOT EXISTS(SELECT FROM scopes, jsonb_array_elements(scope_body->'allowed_actions') declared_action WHERE tenant_id=t AND scope_id=sid AND declared_action->>'name'='mail.send' AND declared_action->>'digest'=p->>'action_digest') THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF NOT EXISTS(SELECT FROM contacts WHERE tenant_id=t AND contact_id=(p->'source_versions'->>'contact_id')::uuid AND client_id=(p->'source_versions'->>'client_id')::uuid AND mailbox=p->'manifest'->'to'->>0) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p->'manifest'->>'invoice_version_id' IS DISTINCT FROM p->'source_versions'->>'invoice_version_id' OR p->'manifest'->>'catalog_revision' IS DISTINCT FROM p->'source_versions'->>'catalog_revision' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF quantity(p->>'contract_revision')<>r.current_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND operation_id=opid) THEN
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid;
   IF o.binding_digest<>p->>'binding_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   response:=to_jsonb(o);
  ELSE
   IF EXISTS(SELECT FROM effect_slots WHERE tenant_id=t AND root_id=id AND slot_name=p->>'slot_name') THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
   IF quantity(p->>'generation')<>1 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   INSERT INTO effect_slots VALUES(t,id,p->>'slot_name',1);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=(p->>'payload_resource_id')::uuid AND state='LIVE' AND verified_at IS NOT NULL AND digest=p->'binding'->'payload'->>'sha256' AND byte_length=quantity(p->>'request_bytes');
   IF NOT FOUND THEN PERFORM fail('RESOURCE_DELETING'); END IF;
   INSERT INTO operations(tenant_id,root_id,scope_id,operation_id,mode,slot_name,generation,node_id,action_digest,contract_revision,plan_revision,policy_epoch,request_digest,binding_digest,payload_resource_id,adapter_config_digest,provider_key,state,retry_until,binding,manifest,plan,source_versions,request_bytes,requested_by)
   VALUES(t,id,sid,opid,'FORWARD',p->>'slot_name',1,(p->>'node_id')::uuid,p->>'action_digest',quantity(p->>'contract_revision'),quantity(p->>'plan_revision'),quantity(p->>'policy_epoch'),p->>'request_digest',p->>'binding_digest',(p->>'payload_resource_id')::uuid,p->>'adapter_config_digest',p->>'provider_key','PROPOSED',(p->>'retry_until')::timestamptz,p->'binding',p->'manifest',p->'plan',coalesce(p->'source_versions','{}'),quantity(p->>'request_bytes'),actor);
   PERFORM pin_operation_resources(t,opid,p);
   FOR er IN SELECT * FROM jsonb_array_elements(coalesce(p->'evidence_records','[]')) LOOP
    IF er->>'tenant_id'<>t::text OR er->>'writer_id'<>'fixture.renderer' OR er->>'truth'<>'TRUE' THEN PERFORM fail('POLICY_DENIED'); END IF;
    INSERT INTO evidence(tenant_id,evidence_id,body,digest,writer_id,expires_at) VALUES(t,(er->>'evidence_id')::uuid,er,er->>'integrity_digest',er->>'writer_id',(er->>'expires_at')::timestamptz) ON CONFLICT(tenant_id,evidence_id) DO NOTHING;
    IF NOT EXISTS(SELECT FROM evidence WHERE tenant_id=t AND evidence_id=(er->>'evidence_id')::uuid AND body=er) THEN PERFORM fail('EVIDENCE_CONFLICT'); END IF;
   END LOOP;
   PERFORM persist_fixed_plan(t,opid,p);
   INSERT INTO review_challenges VALUES(t,(p->>'review_id')::uuid,opid,p->>'binding_digest',p->>'nonce_digest',least(clock_timestamp()+interval '15 minutes',r.deadline));
   UPDATE roots SET lifecycle='PAUSED_REVIEW' WHERE tenant_id=t AND root_id=id;
   PERFORM append_event(t,id,'review.requested',jsonb_build_object('operation_id',opid));
   response:=jsonb_build_object('operation_id',opid,'review_id',p->>'review_id','state','PROPOSED','binding_digest',p->>'binding_digest');
  END IF;
 ELSIF route IN('approve','reserve','commit','attempt','finish','recover','cancel_operation','replay') THEN
  opid:=(p->>'operation_id')::uuid;SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,o.root_id,o.scope_id);
  SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid FOR UPDATE;
  IF route NOT IN('attempt','finish','recover') AND m.role<>'admin' AND NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=o.root_id AND owner_id=actor) AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=o.scope_id AND principal_id=actor) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p ? 'binding_digest' AND o.binding_digest<>p->>'binding_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF route='approve' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF o.state<>'PROPOSED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   SELECT * INTO rv FROM review_challenges WHERE tenant_id=t AND operation_id=opid AND review_id=(p->>'review_id')::uuid;
   IF NOT FOUND OR rv.nonce_digest<>p->>'nonce_digest' OR rv.binding_digest<>p->>'binding_digest' THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   IF rv.expires_at<=clock_timestamp() THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
   SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=o.root_id;
   IF ((p->>'commit_before')::timestamptz>r.deadline OR (p->>'commit_before')::timestamptz>rv.expires_at) OR (p->>'retry_until')::timestamptz<>o.retry_until OR quantity(p->>'max_request_bytes')<>o.request_bytes OR quantity(p->>'max_attempts')<>3 THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   INSERT INTO approvals VALUES(t,gen_random_uuid(),rv.review_id,opid,actor,o.binding_digest,coalesce(p->>'decision','APPROVE'),o.policy_epoch,m.revision,clock_timestamp(),(p->>'commit_before')::timestamptz,(p->>'retry_until')::timestamptz,quantity(p->>'max_attempts'),quantity(p->>'max_request_bytes'));
   UPDATE node_executions SET state=CASE WHEN coalesce(p->>'decision','APPROVE')='APPROVE' THEN 'WAITING_REVIEW' ELSE 'BLOCKED' END,reason_code='VALIDATION_REQUIRED' WHERE tenant_id=t AND operation_id=opid;
   PERFORM append_event(t,o.root_id,'review.decided',jsonb_build_object('operation_id',opid));
  ELSIF route='reserve' THEN
   PERFORM live_gate(o);
   IF o.plan ? 'ir' AND o.state='PROPOSED' THEN
    PERFORM record_fixed_validation(t,o.operation_id,p->'validation_report',true);
    UPDATE node_executions SET state='READY',reason_code=NULL WHERE tenant_id=t AND operation_id=opid;
   END IF;
   IF o.state='PROPOSED' THEN
    UPDATE node_executions SET state='AUTHORIZING' WHERE tenant_id=t AND operation_id=opid;
    PERFORM ledger_hold(t,o.root_id,o.scope_id,opid,NULL,'send_ops',1);
    UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=opid;
    tid:=gen_random_uuid();INSERT INTO tickets VALUES(t,tid,opid,encode(sha256(convert_to(tid::text,'UTF8')),'hex'),clock_timestamp()+interval '30 seconds','UNUSED');
    PERFORM append_event(t,o.root_id,'reservation.held',jsonb_build_object('operation_id',opid));
   ELSE SELECT ticket_id INTO tid FROM tickets WHERE tenant_id=t AND operation_id=opid AND state='UNUSED'; END IF;
  ELSIF route='commit' THEN
   IF o.state<>'RESERVED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM live_gate(o);
   UPDATE tickets SET state='CONSUMED' WHERE tenant_id=t AND operation_id=opid AND ticket_id=(p->>'ticket_id')::uuid AND state='UNUSED' AND expires_at>clock_timestamp();
   IF NOT FOUND THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
   UPDATE operations SET state='DISPATCH_COMMITTED',dispatch_committed_at=clock_timestamp() WHERE tenant_id=t AND operation_id=opid;
   UPDATE roots SET lifecycle='RUNNING' WHERE tenant_id=t AND root_id=o.root_id;
   PERFORM append_event(t,o.root_id,'dispatch.committed',jsonb_build_object('operation_id',opid));
  ELSIF route='replay' THEN
   IF o.state<>'OUTCOME_UNKNOWN' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM live_gate(o);
   IF NOT EXISTS(SELECT FROM connector_configs WHERE tenant_id=t AND config_digest=o.adapter_config_digest AND enabled AND capabilities->>'safe_ambiguity_replay'='true') THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   UPDATE operations SET replay_requested=true WHERE tenant_id=t AND operation_id=opid;
   PERFORM append_event(t,o.root_id,'operation.replay_requested',jsonb_build_object('operation_id',opid));
  ELSIF route='attempt' THEN
   PERFORM require_service();IF NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF o.state NOT IN('DISPATCH_COMMITTED','OUTCOME_UNKNOWN') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF quantity(p->>'expected_fence')<>o.fence THEN PERFORM fail('LEASE_FENCED'); END IF;
   PERFORM live_gate(o);
   SELECT * INTO a FROM approvals WHERE tenant_id=t AND operation_id=opid AND decision='APPROVE';
   IF o.attempt_count>=a.max_attempts OR o.request_bytes>a.max_request_bytes THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
   SELECT * INTO cfg FROM connector_configs WHERE tenant_id=t AND config_digest=o.adapter_config_digest AND enabled ORDER BY config_revision DESC LIMIT 1;
   IF o.state='OUTCOME_UNKNOWN' AND NOT o.replay_requested THEN PERFORM fail('REPLAY_NOT_REQUESTED'); END IF;
   IF o.state='OUTCOME_UNKNOWN' AND NOT coalesce((cfg.capabilities->>'safe_ambiguity_replay')::boolean,false) THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   IF o.first_attempt_at IS NOT NULL AND cfg.capabilities ? 'window_seconds' AND clock_timestamp()>=o.first_attempt_at+quantity(cfg.capabilities->>'window_seconds')*interval '1 second' THEN PERFORM fail('RETRY_WINDOW_CLOSED'); END IF;
   PERFORM ledger_charge(t,o.scope_id,'attempt_calls',1);PERFORM ledger_charge(t,o.scope_id,'app_egress_bytes',o.request_bytes);
   n:=o.attempt_count+1;
   INSERT INTO attempts VALUES(t,opid,n,o.fence+1,o.request_digest,clock_timestamp(),NULL,o.request_bytes,'STARTED');
   UPDATE operations SET state='ATTEMPT_STARTED',fence=fence+1,attempt_count=n,first_attempt_at=coalesce(first_attempt_at,clock_timestamp()),lease_owner=(p->>'worker_id')::uuid,lease_expires_at=clock_timestamp()+interval '15 seconds',replay_requested=false WHERE tenant_id=t AND operation_id=opid;
   PERFORM append_event(t,o.root_id,'attempt.started',jsonb_build_object('operation_id',opid,'number',n::text,'charged_bytes',o.request_bytes::text));
  ELSIF route='finish' THEN
   PERFORM require_service();IF NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
   n:=quantity(p->>'attempt_number');
   IF NOT EXISTS(SELECT FROM attempts WHERE tenant_id=t AND operation_id=opid AND number=n AND request_digest=o.request_digest AND fence=quantity(p->>'fence')) THEN PERFORM fail('LEASE_FENCED'); END IF;
   IF p->>'outcome' NOT IN('ACCEPTED','NO_EFFECT','UNKNOWN') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   outcome:=CASE p->>'outcome' WHEN 'ACCEPTED' THEN 'SUCCEEDED'::operation_state WHEN 'NO_EFFECT' THEN 'FAILED_NO_EFFECT'::operation_state ELSE 'OUTCOME_UNKNOWN'::operation_state END;
   IF o.state IN('SUCCEEDED','FAILED_NO_EFFECT','CONSERVATIVE_SPENT') THEN
    IF o.state<>outcome AND outcome<>'OUTCOME_UNKNOWN' THEN
     INSERT INTO receipt_conflicts(tenant_id,operation_id,evidence) VALUES(t,opid,p->'evidence');
     UPDATE roots SET health_flags=array_append(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id AND NOT 'UNCERTAIN_EFFECT'=ANY(health_flags);
     PERFORM append_event(t,o.root_id,'incident.opened',jsonb_build_object('code','RECEIPT_CONFLICT','operation_id',opid));
    END IF;
   ELSE
    IF o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
    IF outcome='OUTCOME_UNKNOWN' AND (n<>o.attempt_count OR quantity(p->>'fence')<>o.fence) THEN PERFORM fail('LEASE_FENCED'); END IF;
    INSERT INTO receipts VALUES(t,gen_random_uuid(),opid,n,CASE p->>'outcome' WHEN 'ACCEPTED' THEN 'ACCEPTED' WHEN 'NO_EFFECT' THEN 'PROVEN_NO_EFFECT' ELSE 'UNKNOWN' END,p->>'provider_message_id',coalesce(p->'evidence','{}'),encode(sha256(convert_to(coalesce(p->'evidence','{}')::text,'UTF8')),'hex'));
    UPDATE attempts SET ended_at=clock_timestamp(),outcome=p->>'outcome' WHERE tenant_id=t AND operation_id=opid AND number=n;
    IF outcome IN('SUCCEEDED','FAILED_NO_EFFECT') THEN PERFORM ledger_settle(t,opid,NULL,outcome='SUCCEEDED'); END IF;
    UPDATE operations SET state=outcome,lease_owner=NULL,lease_expires_at=NULL WHERE tenant_id=t AND operation_id=opid;
    IF outcome='SUCCEEDED' THEN
     UPDATE roots SET outcome='SUCCEEDED',lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=o.root_id;
     IF NOT EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND state='OUTCOME_UNKNOWN') THEN UPDATE roots SET health_flags=array_remove(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id; END IF;
    ELSIF outcome='FAILED_NO_EFFECT' THEN UPDATE roots SET outcome='FAILED',lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=o.root_id;
    END IF;
    IF outcome='OUTCOME_UNKNOWN' THEN UPDATE roots SET health_flags=array_append(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id AND NOT 'UNCERTAIN_EFFECT'=ANY(health_flags); END IF;
    PERFORM append_event(t,o.root_id,'operation.'||lower(p->>'outcome'),jsonb_build_object('operation_id',opid,'number',n::text));
   END IF;
  ELSIF route='recover' THEN
   PERFORM require_service();
   IF o.state='ATTEMPT_STARTED' AND o.lease_expires_at<=clock_timestamp() THEN
    UPDATE operations SET state='OUTCOME_UNKNOWN',fence=fence+1,lease_owner=NULL,lease_expires_at=NULL WHERE tenant_id=t AND operation_id=opid;
    UPDATE roots SET health_flags=array_append(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id AND NOT 'UNCERTAIN_EFFECT'=ANY(health_flags);
    UPDATE attempts SET outcome='UNKNOWN',ended_at=clock_timestamp() WHERE tenant_id=t AND operation_id=opid AND number=o.attempt_count AND attempts.outcome='STARTED';
    PERFORM append_event(t,o.root_id,'operation.unknown',jsonb_build_object('operation_id',opid,'reason','LEASE_EXPIRED'));
   END IF;
  ELSE
   IF o.attempt_count<>0 OR o.state NOT IN('PROPOSED','RESERVED','DISPATCH_COMMITTED') THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   PERFORM ledger_settle(t,opid,NULL,false);UPDATE operations SET state='CANCELLED_NO_ATTEMPT',fence=fence+1 WHERE tenant_id=t AND operation_id=opid;
   UPDATE tickets SET state='REVOKED' WHERE tenant_id=t AND operation_id=opid AND state='UNUSED';
   PERFORM append_event(t,o.root_id,'operation.cancelled',jsonb_build_object('operation_id',opid));
  END IF;
  SELECT to_jsonb(operations.*) INTO response FROM operations WHERE tenant_id=t AND operation_id=opid;
  IF tid IS NOT NULL THEN response:=response||jsonb_build_object('ticket_id',tid); END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO command_dedup VALUES(t,actor,route,command_key,request_hash,response);
 RETURN response;
END $$;
CREATE OR REPLACE FUNCTION live_gate(o operations,needs_approval boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE evidence_ref jsonb; r roots;a approvals;c connector_configs; m memberships; b jsonb; contract jsonb; inv invoice_versions; BEGIN
 SELECT * INTO r FROM roots WHERE tenant_id=o.tenant_id AND root_id=o.root_id;
 SELECT body INTO contract FROM contract_revisions WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=r.current_revision;
 IF contract->>'client_id' IS DISTINCT FROM o.source_versions->>'client_id' OR contract->>'contact_id' IS DISTINCT FROM o.source_versions->>'contact_id' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF NOT coalesce((SELECT (body->>'send')::boolean FROM policy_versions WHERE tenant_id=o.tenant_id AND epoch=o.policy_epoch),false) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM operations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND operation_id<>o.operation_id AND mode='FORWARD' AND state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
 IF EXISTS(SELECT FROM tenants WHERE tenant_id=o.tenant_id AND (stopped OR policy_epoch<>o.policy_epoch)) OR r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF r.current_revision<>o.contract_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
 IF clock_timestamp()>=r.deadline OR clock_timestamp()>=o.retry_until THEN PERFORM fail('RETRY_WINDOW_CLOSED'); END IF;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=o.contract_revision) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF EXISTS(SELECT FROM scopes WHERE tenant_id=o.tenant_id AND scope_id IN(SELECT scope_id FROM ancestor_ids(o.tenant_id,o.scope_id)) AND revoked_at IS NOT NULL) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF o.requested_by IS NOT NULL AND NOT EXISTS(SELECT FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=o.requested_by AND revoked_at IS NULL AND role IN('owner','admin','reviewer','agent') AND coalesce((entitlement->>'send')::boolean,false)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 PERFORM 1 FROM contacts WHERE tenant_id=o.tenant_id AND contact_id=(o.source_versions->>'contact_id')::uuid FOR SHARE;
 PERFORM 1 FROM current_invoice_pointer WHERE tenant_id=o.tenant_id AND client_id=(o.source_versions->>'client_id')::uuid FOR SHARE;
 SELECT * INTO c FROM connector_configs WHERE tenant_id=o.tenant_id AND config_digest=o.adapter_config_digest AND enabled ORDER BY config_revision DESC LIMIT 1;
 IF NOT FOUND THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF o.source_versions ? 'contact_id' AND NOT EXISTS(SELECT FROM contacts WHERE tenant_id=o.tenant_id AND contact_id=(o.source_versions->>'contact_id')::uuid AND revision=quantity(o.source_versions->>'contact_revision')) THEN PERFORM fail('VERSION_CHANGED'); END IF;
 IF o.source_versions ? 'client_id' THEN
  SELECT * INTO inv FROM invoice_versions WHERE tenant_id=o.tenant_id AND client_id=(o.source_versions->>'client_id')::uuid AND version_id=(o.source_versions->>'invoice_version_id')::uuid AND approved;
  IF NOT FOUND THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF contract->'freshness'->>'mode'='SNAPSHOT' THEN
   IF contract->'freshness'->>'snapshot_invoice_version'<>o.source_versions->>'invoice_version_id' THEN PERFORM fail('VERSION_CHANGED'); END IF;
  ELSIF contract->'freshness'->>'mode'='LOCAL_CURRENT_AT_COMMIT' THEN
   IF NOT EXISTS(SELECT FROM current_invoice_pointer WHERE tenant_id=o.tenant_id AND client_id=inv.client_id AND version_id=inv.version_id AND catalog_revision=quantity(o.source_versions->>'catalog_revision') AND complete) THEN PERFORM fail('VERSION_CHANGED'); END IF;
   IF inv.synced_at+quantity(contract->'freshness'->>'max_sync_age_seconds')*interval '1 second'<=clock_timestamp() THEN PERFORM fail('STALE_EVIDENCE'); END IF;
  ELSE PERFORM fail('UNKNOWN_CRITICAL_FACT'); END IF;
 END IF;
 FOR evidence_ref IN SELECT * FROM jsonb_array_elements(coalesce(o.manifest->'label'->'provenance','[]')) LOOP
  IF NOT evidence_current(o.tenant_id,(evidence_ref#>>'{}')::uuid) THEN PERFORM fail('STALE_EVIDENCE'); END IF;
 END LOOP;
 IF needs_approval THEN
  SELECT * INTO a FROM approvals WHERE tenant_id=o.tenant_id AND operation_id=o.operation_id AND decision='APPROVE';
  IF NOT FOUND THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
  IF a.binding_digest<>o.binding_digest OR a.policy_epoch<>o.policy_epoch THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  SELECT * INTO m FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=a.actor_id AND principal_kind='HUMAN' AND role IN('owner','admin','reviewer') AND coalesce((entitlement->>'send')::boolean,false) AND revision=a.entitlement_revision AND revoked_at IS NULL ORDER BY role LIMIT 1 FOR SHARE;
  IF NOT FOUND OR NOT(m.entitlement->'client_ids' ? (contract->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF (o.state IN('PROPOSED','RESERVED') AND clock_timestamp()>=a.commit_before) OR clock_timestamp()>=a.retry_until THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
 END IF;
END $$;
REVOKE ALL ON FUNCTION evidence_current(uuid,uuid,uuid[]),guard_root_node_bound(),record_fixed_validation(uuid,uuid,jsonb,boolean),persist_fixed_plan(uuid,uuid,jsonb),project_fixed_node() FROM PUBLIC;
GRANT SELECT ON node_executions,semantic_manifests,validation_reports,evidence_manifests TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery;
ALTER POLICY tenant_rows ON semantic_manifests USING(tenant_id=current_tenant() AND can_read() AND can_read_root(root_id));
ALTER POLICY tenant_rows ON evidence_manifests USING(tenant_id=current_tenant() AND can_read() AND can_read_root(root_id));
ALTER POLICY tenant_rows ON node_executions USING(tenant_id=current_tenant() AND can_read() AND can_read_operation(operation_id));
ALTER POLICY tenant_rows ON validation_reports USING(tenant_id=current_tenant() AND can_read() AND EXISTS(SELECT FROM semantic_manifests s WHERE s.tenant_id=validation_reports.tenant_id AND s.digest=validation_reports.semantic_digest AND can_read_root(s.root_id)));
INSERT INTO schema_migrations(version) VALUES('009_fixed_execution');
COMMIT;
