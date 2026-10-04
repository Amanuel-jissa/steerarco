-- Delegated controlled-document adapter; reuses existing ledger, pins and CAS.
BEGIN;
SET search_path=steerarco,pg_catalog,pg_temp;
CREATE TABLE agent_initialization_plans (
 tenant_id uuid NOT NULL,operation_id uuid NOT NULL,root_id uuid NOT NULL,
 package_digest digest256 NOT NULL,plan jsonb NOT NULL,validation jsonb NOT NULL,
 PRIMARY KEY(tenant_id,operation_id),FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,root_id) REFERENCES agent_task_bindings);
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON agent_initialization_plans FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TABLE agent_execution_plans (
 tenant_id uuid NOT NULL,operation_id uuid NOT NULL,root_id uuid NOT NULL,
 package_digest digest256 NOT NULL,binding_digest digest256 NOT NULL,
 plan_digest digest256 NOT NULL,plan jsonb NOT NULL,validation jsonb NOT NULL,
 review_id uuid NOT NULL,created_by uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,operation_id),FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,root_id) REFERENCES agent_task_bindings,
 FOREIGN KEY(tenant_id,review_id) REFERENCES review_challenges);
CREATE TABLE agent_execution_approvals (
 tenant_id uuid NOT NULL,operation_id uuid NOT NULL,approval_id uuid NOT NULL,
 plan_digest digest256 NOT NULL,validation jsonb NOT NULL,
 PRIMARY KEY(tenant_id,operation_id),FOREIGN KEY(tenant_id,operation_id) REFERENCES agent_execution_plans,
 FOREIGN KEY(tenant_id,approval_id) REFERENCES approvals);
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON agent_execution_plans FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON agent_execution_approvals FOR EACH ROW EXECUTE FUNCTION immutable_row();

CREATE FUNCTION agent_document_authority(t uuid,r uuid,s uuid,doc uuid,action text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;sc scopes;c jsonb;BEGIN
 m:=gate();PERFORM agent_active_scope(t,r);
 SELECT * INTO sc FROM scopes WHERE tenant_id=t AND root_id=r AND scope_id=s;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
 IF sc.scope_id IS NULL OR (sc.principal_id<>current_principal() AND NOT(m.principal_kind='HUMAN' AND (m.role='admin' OR c->>'owner_id'=current_principal()::text))) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id IN(SELECT scope_id FROM ancestor_ids(t,s)) AND revoked_at IS NOT NULL) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF m.role NOT IN('agent','owner','admin','reviewer') OR coalesce(m.entitlement->>'docs','false')<>'true' OR NOT coalesce(m.entitlement->'client_ids' ? (c->>'client_id'),false) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF NOT EXISTS(SELECT FROM policy_versions p JOIN tenants q ON q.tenant_id=p.tenant_id AND q.policy_epoch=p.epoch WHERE p.tenant_id=t AND p.body->>'docs'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF NOT coalesce(sc.scope_body->'document_ids' ? doc::text,false) OR NOT EXISTS(SELECT FROM jsonb_array_elements(sc.scope_body->'allowed_actions') a WHERE a->>'name'=action) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF EXISTS(SELECT FROM documents WHERE tenant_id=t AND document_id=doc AND NOT coalesce(sc.scope_body->'client_ids' ? client_id::text,false)) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r AND state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
END$$;

CREATE FUNCTION agent_document_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;root_ roots;
 r uuid;s uuid;doc uuid;blob uuid;original_blob uuid;v uuid;ob uuid;op uuid;ids uuid[];newids uuid[];allids uuid[];
 d documents;o obligations;operation_ operations;response jsonb;old command_dedup;c jsonb;expiry timestamptz;binding_ jsonb;review uuid;h text;
 plan_ agent_execution_plans;approval_ approvals;plan_digest_ text;pkg approved_domain_packages;
BEGIN
 m:=gate();IF NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p->'request') IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 r:=(p->>'root_id')::uuid;
 -- Rank-zero command mutex precedes root/ancestor locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'agent.document.'||route_||key_,0));
 h:=kernel_semantic_digest('agent-document-command',p->'request');
 IF route_='cached' THEN
  PERFORM package_registry_read('task',r::text);
  SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='agent.document.'||(p->>'cached_route') AND command_key=key_;
  IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH');END IF;RETURN old.response_reference;END IF;RETURN NULL;
 END IF;
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='agent.document.'||route_ AND command_key=key_;
 IF FOUND THEN PERFORM package_registry_read('task',r::text);IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH');END IF;RETURN old.response_reference;END IF;
 s:=agent_active_scope(t,r);SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=r;
 SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=(SELECT package_digest FROM agent_task_bindings WHERE tenant_id=t AND root_id=r) FOR SHARE;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision;
 doc:=coalesce((p->>'document_id')::uuid,(c->'scope'->'document_ids'->>0)::uuid);
 IF p ? 'obligation_id' THEN
  SELECT * INTO o FROM obligations WHERE tenant_id=t AND root_id=r AND obligation_id=(p->>'obligation_id')::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;s:=o.scope_id;doc:=o.target_document_id;ob:=o.obligation_id;
  SELECT * INTO operation_ FROM operations WHERE tenant_id=t AND operation_id=o.forward_operation_id FOR UPDATE;
  SELECT * INTO plan_ FROM agent_execution_plans WHERE tenant_id=t AND operation_id=o.forward_operation_id;
 END IF;
 PERFORM agent_document_authority(t,r,s,doc,'docs.prepare_recovery');
 SELECT * INTO d FROM documents WHERE tenant_id=t AND document_id=doc FOR UPDATE;
 IF ob IS NOT NULL THEN SELECT * INTO o FROM obligations WHERE tenant_id=t AND obligation_id=ob FOR UPDATE;END IF;
 IF route_='inspect' THEN
  response:=CASE WHEN ob IS NOT NULL THEN obligation_view(t,ob) ELSE jsonb_build_object('document_id',doc,'head_version_id',d.head_version_id,'blob_id',(SELECT blob_resource_id FROM versions WHERE tenant_id=t AND document_id=doc AND version_id=d.head_version_id)) END;
  IF plan_.operation_id IS NOT NULL THEN response:=response||jsonb_build_object('execution_plan',to_jsonb(plan_),'approved',EXISTS(SELECT FROM agent_execution_approvals WHERE tenant_id=t AND operation_id=plan_.operation_id));END IF;
  RETURN response;
 ELSIF route_='initialize' THEN
  IF d.document_id IS NOT NULL THEN response:=jsonb_build_object('document_id',doc,'head_version_id',d.head_version_id);
  ELSE
   blob:=(p->>'blob_id')::uuid;ids:=verified_closure(t,blob,(p->>'verification_id')::uuid);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
   PERFORM verified_closure(t,blob,(p->>'verification_id')::uuid);
   IF pkg.manifest->'initialization'->>'content_sha256' IS NULL OR pkg.manifest->'initialization'->>'action' IS DISTINCT FROM 'docs.prepare_recovery' OR (SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=blob) IS DISTINCT FROM pkg.manifest->'initialization'->>'content_sha256' THEN PERFORM fail('UNAPPROVED_INITIAL_CONTENT'); END IF;
   op:=(p->>'operation_id')::uuid;
   IF p->'validation'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->>'concrete' IS DISTINCT FROM 'true' OR p->'validation'->>'semantic_digest' IS DISTINCT FROM kernel_semantic_digest('ir',p->'plan'->'ir') OR p->'plan'->'ir'->>'tenant_id' IS DISTINCT FROM t::text OR p->'plan'->'ir'->>'root_id' IS DISTINCT FROM r::text OR p->'plan'->'ir'->>'contract_digest' IS DISTINCT FROM (SELECT digest FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision) OR p->'plan'->'ir'->'nodes'->0->'bindings'->'operation'->>'object_id' IS DISTINCT FROM op::text OR p->'plan'->'ir'->'nodes'->0->'bindings'->'document'->>'object_id' IS DISTINCT FROM doc::text OR p->'plan'->'ir'->'nodes'->0->'action'->>'name' IS DISTINCT FROM 'docs.prepare_recovery' OR p->'plan'->'domain' IS DISTINCT FROM pkg.manifest->'domain' THEN PERFORM fail('INVALID_PLAN'); END IF;
   binding_:=jsonb_build_object('document_id',doc,'blob_id',blob,'sha256',pkg.manifest->'initialization'->>'content_sha256','effect','INITIALIZE_PERMANENT_EMPTY_DOC','package_digest',pkg.digest,'plan_digest',kernel_semantic_digest('ir',p->'plan'->'ir'));
   PERFORM local_operation(t,r,s,op,'document-initialize-'||doc::text,'FORWARD',blob,binding_,'docs.prepare_recovery/1',root_.deadline);
   INSERT INTO agent_initialization_plans VALUES(t,op,r,pkg.digest,p->'plan',p->'validation');
   PERFORM ledger_hold(t,r,s,op,NULL,'write_ops',1);PERFORM ledger_hold(t,r,s,op,NULL,'attempt_calls',1);
   UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=op;
   INSERT INTO documents VALUES(t,doc,(c->>'client_id')::uuid,NULL,1,jsonb_build_object('classification','INTERNAL'));
   v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,blob,NULL,op);
   UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc;
   PERFORM finish_local_operation(t,op,jsonb_build_object('document_id',doc,'result_version_id',v,'effect','INITIALIZE_PERMANENT_EMPTY_DOC'));
   PERFORM ledger_settle(t,op,NULL,true);
   PERFORM append_event(t,r,'document.initialized',jsonb_build_object('operation_id',op,'document_id',doc,'package_digest',pkg.digest));
   response:=jsonb_build_object('document_id',doc,'head_version_id',v);
  END IF;
 ELSIF route_='prepare' THEN
  PERFORM agent_document_authority(t,r,s,doc,'docs.prepare_recovery');
  PERFORM agent_document_authority(t,r,s,doc,'docs.overwrite');
  PERFORM agent_document_authority(t,r,s,doc,'docs.restore');
  IF d.head_version_id IS DISTINCT FROM (p->>'expected_head_version')::uuid THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF EXISTS(SELECT FROM obligations WHERE tenant_id=t AND target_document_id=doc AND state IN('PREPARED','ACTIVE','RESTORING','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED')) THEN PERFORM fail('UNRESOLVED_OBLIGATION'); END IF;
  SELECT blob_resource_id INTO original_blob FROM versions WHERE tenant_id=t AND document_id=doc AND version_id=d.head_version_id;
  blob:=(p->>'new_blob_id')::uuid;
  IF encode(sha256(convert_to(p->>'proposed_content','UTF8')),'hex') IS DISTINCT FROM (SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=blob) THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  ids:=verified_closure(t,original_blob,(p->>'verification_id')::uuid);newids:=verified_closure(t,blob,(p->>'new_verification_id')::uuid);allids:=ids||newids;
  PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(allids) ORDER BY resource_id FOR UPDATE;
  PERFORM verified_closure(t,original_blob,(p->>'verification_id')::uuid);PERFORM verified_closure(t,blob,(p->>'new_verification_id')::uuid);
  SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
  expiry:=clock_timestamp()+make_interval(secs=>least(quantity(c->'recovery'->>'authority_ttl_seconds'),259200)::double precision);
  IF expiry<=clock_timestamp() THEN PERFORM fail('RECOVERY_AUTHORITY_EXPIRED'); END IF;
  ob:=gen_random_uuid();op:=(p->>'operation_id')::uuid;
  IF op IS NULL OR NOT EXISTS(SELECT FROM jsonb_path_query(c->'goal','$.** ? (@.kind == "object" && @.type == "operation")') anchor WHERE anchor->>'id'=op::text) THEN PERFORM fail('GOAL_BINDING_MISMATCH'); END IF;
  binding_:=jsonb_build_object('document_id',doc,'expected_head_version',d.head_version_id,'blob_id',blob,'sha256',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=blob),'proposed_content',p->>'proposed_content','acl_revision',d.acl_revision::text);
  PERFORM local_operation(t,r,s,op,'document-forward-'||ob::text,'FORWARD',blob,binding_,'docs.overwrite/1',expiry);
  INSERT INTO obligations(tenant_id,obligation_id,root_id,scope_id,target_document_id,original_version_id,snapshot_resource_id,key_resource_id,forward_operation_id,state,revision,authority_expires_at,ordinary_retention_until,original_digest,original_label,document_acl_revision)
  VALUES(t,ob,r,s,doc,d.head_version_id,original_blob,(SELECT resource_id FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) AND kind='KEY_VERSION'),op,'PREPARED',1,expiry,clock_timestamp()+interval '7 days',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=original_blob),d.label,d.acl_revision);
  PERFORM ledger_hold(t,r,s,NULL,ob,'write_ops',1);PERFORM ledger_hold(t,r,s,NULL,ob,'attempt_calls',1);
  PERFORM ledger_hold(t,r,s,op,NULL,'write_ops',1);
  UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=op;
  INSERT INTO dependency_pins SELECT t,gen_random_uuid(),x,NULL,ob,true FROM unnest(ids) x;
  INSERT INTO dependency_pins SELECT t,gen_random_uuid(),x,op,NULL,true FROM unnest(newids) x;
  PERFORM append_event(t,r,'obligation.prepared',jsonb_build_object('obligation_id',ob,'document_id',doc,'original_digest',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=original_blob)));
  response:=obligation_view(t,ob);
 ELSIF route_='attach_plan' THEN
  IF o.state<>'PREPARED' OR plan_.operation_id IS NOT NULL THEN PERFORM fail('INVALID_TRANSITION'); END IF;
  IF p->>'binding_digest' IS DISTINCT FROM operation_.binding_digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  IF p->'plan'->'native'->'ir'->>'root_id' IS DISTINCT FROM r::text OR p->'plan'->'native'->'ir'->>'tenant_id' IS DISTINCT FROM t::text OR p->'plan'->'native'->'ir'->>'contract_digest' IS DISTINCT FROM (SELECT digest FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision) OR p->'plan'->'native'->'ir'->'nodes'->0->'bindings'->'operation'->>'object_id' IS DISTINCT FROM operation_.operation_id::text THEN PERFORM fail('INVALID_PLAN'); END IF;
  IF p->'validation'->'native'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'compiled'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'native'->>'semantic_digest' IS DISTINCT FROM kernel_semantic_digest('ir',p->'plan'->'native'->'ir') OR p->'validation'->'compiled'->>'semantic_digest' IS DISTINCT FROM kernel_semantic_digest('ir',p->'plan'->'compiled_ir') THEN PERFORM fail('INVALID_PLAN'); END IF;
  plan_digest_:=kernel_semantic_digest('execution-plan',p->'plan');review:=gen_random_uuid();
  INSERT INTO review_challenges VALUES(t,review,operation_.operation_id,operation_.binding_digest,kernel_semantic_digest('plan-review',jsonb_build_object('review_id',review,'plan_digest',plan_digest_)),least(root_.deadline,o.authority_expires_at));
  INSERT INTO agent_execution_plans VALUES(t,operation_.operation_id,r,pkg.digest,operation_.binding_digest,plan_digest_,p->'plan',p->'validation',review,actor,clock_timestamp());
  response:=jsonb_build_object('operation_id',operation_.operation_id,'plan_digest',plan_digest_,'review_id',review);
 ELSIF route_ IN('approve','execute') THEN
  PERFORM agent_document_authority(t,r,s,doc,'docs.overwrite');PERFORM agent_document_authority(t,r,s,doc,'docs.restore');
  IF plan_.operation_id IS NULL OR p->>'binding_digest' IS DISTINCT FROM operation_.binding_digest OR p->>'plan_digest' IS DISTINCT FROM plan_.plan_digest OR plan_.binding_digest<>operation_.binding_digest OR plan_.package_digest<>pkg.digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  IF route_='approve' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('HUMAN_APPROVAL_REQUIRED');END IF;
   IF o.state<>'PREPARED' OR root_.deadline<=clock_timestamp() OR o.authority_expires_at<=clock_timestamp() THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF p->'validation'->'native'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'compiled'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'native'->>'concrete' IS DISTINCT FROM 'true' OR p->'validation'->'compiled'->>'concrete' IS DISTINCT FROM 'true' THEN PERFORM fail('INVALID_PLAN'); END IF;
   IF NOT EXISTS(SELECT FROM agent_execution_approvals WHERE tenant_id=t AND operation_id=operation_.operation_id) THEN
    op:=gen_random_uuid();
    INSERT INTO approvals VALUES(t,op,plan_.review_id,operation_.operation_id,actor,operation_.binding_digest,'APPROVE',operation_.policy_epoch,m.revision,clock_timestamp(),least(root_.deadline,o.authority_expires_at),least(root_.deadline,o.authority_expires_at),1,0);
    INSERT INTO agent_execution_approvals VALUES(t,operation_.operation_id,op,plan_.plan_digest,p->'validation');
   END IF;
   response:=jsonb_build_object('status','APPROVED','operation_id',operation_.operation_id,'plan_digest',plan_.plan_digest);
  ELSE
   SELECT a.* INTO approval_ FROM approvals a JOIN agent_execution_approvals e ON e.tenant_id=a.tenant_id AND e.approval_id=a.approval_id WHERE a.tenant_id=t AND e.operation_id=operation_.operation_id AND e.plan_digest=plan_.plan_digest;
   IF NOT FOUND THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
   IF approval_.decision<>'APPROVE' OR approval_.commit_before<=clock_timestamp() OR approval_.retry_until<=clock_timestamp() OR approval_.policy_epoch<>(SELECT policy_epoch FROM tenants WHERE tenant_id=t) OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=approval_.actor_id AND principal_kind='HUMAN' AND role IN('owner','admin') AND revoked_at IS NULL AND revision=approval_.entitlement_revision AND entitlement->>'docs'='true' AND entitlement->'client_ids' ? (c->>'client_id')) THEN PERFORM fail('APPROVAL_REVOKED'); END IF;
   IF p->'validation'->'native'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'compiled'->>'valid' IS DISTINCT FROM 'true' OR p->'validation'->'native'->>'concrete' IS DISTINCT FROM 'true' OR p->'validation'->'compiled'->>'concrete' IS DISTINCT FROM 'true' OR p->'validation'->'native'->>'semantic_digest' IS DISTINCT FROM kernel_semantic_digest('ir',plan_.plan->'native'->'ir') OR p->'validation'->'compiled'->>'semantic_digest' IS DISTINCT FROM kernel_semantic_digest('ir',plan_.plan->'compiled_ir') THEN PERFORM fail('INVALID_PLAN'); END IF;
   IF o.state<>'PREPARED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF o.authority_expires_at<=clock_timestamp() THEN PERFORM fail('RECOVERY_AUTHORITY_EXPIRED'); END IF;
   IF d.head_version_id<>o.original_version_id OR d.acl_revision IS DISTINCT FROM o.document_acl_revision OR d.label IS DISTINCT FROM o.original_label THEN PERFORM fail('VERSION_CHANGED'); END IF;

   IF operation_.policy_epoch<>(SELECT policy_epoch FROM tenants WHERE tenant_id=t) OR operation_.contract_revision<>(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r) THEN PERFORM fail('VERSION_CHANGED'); END IF;
   ids:=verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);newids:=verified_closure(t,operation_.payload_resource_id,(p->>'new_verification_id')::uuid);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids||newids) ORDER BY resource_id FOR UPDATE;
   PERFORM verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);PERFORM verified_closure(t,operation_.payload_resource_id,(p->>'new_verification_id')::uuid);
   IF EXISTS(SELECT FROM unnest(ids) required_id WHERE NOT EXISTS(SELECT FROM dependency_pins WHERE tenant_id=t AND obligation_id=ob AND resource_id=required_id AND active)) OR NOT EXISTS(SELECT FROM reservations WHERE tenant_id=t AND obligation_id=ob AND dimension='write_ops' AND state='HELD') THEN PERFORM fail('RECOVERY_HOLD_MISSING'); END IF;
   PERFORM ledger_hold(t,r,s,operation_.operation_id,NULL,'attempt_calls',1);
   v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,operation_.payload_resource_id,d.head_version_id,operation_.operation_id);
   UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc AND head_version_id=o.original_version_id;
   IF NOT FOUND THEN PERFORM fail('RECOVERY_CONFLICT'); END IF;
   PERFORM finish_local_operation(t,operation_.operation_id,jsonb_build_object('document_id',doc,'result_version_id',v));
   PERFORM ledger_settle(t,operation_.operation_id,NULL,true);
   UPDATE obligations SET state='ACTIVE',forward_result_version_id=v,revision=revision+1 WHERE tenant_id=t AND obligation_id=ob;
   UPDATE dependency_pins SET active=false WHERE tenant_id=t AND operation_id=operation_.operation_id AND active;
   PERFORM append_event(t,r,'obligation.active',jsonb_build_object('obligation_id',ob,'result_version_id',v));
   -- A trusted local receipt fulfills only the exact single observed goal
   -- declared by this approved action, never arbitrary modeled predicates.
   IF c->'goal'->>'op'='atom' AND jsonb_array_length(c->'goal'->'args')=1 AND c->'goal'->'args'->0->>'id'=operation_.operation_id::text AND EXISTS(SELECT FROM jsonb_array_elements(pkg.manifest->'actions') a WHERE a->'action'->>'name'='docs.overwrite' AND a->'trusted_live_writes' ? (c->'goal'->>'name')) THEN
    UPDATE roots SET outcome='SUCCEEDED',lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=r;
    PERFORM append_event(t,r,'task.goal_verified',jsonb_build_object('operation_id',operation_.operation_id,'receipt','CONTROLLED_CAS_VERIFIED'));
   END IF;
   response:=obligation_view(t,ob);
  END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO command_dedup VALUES(t,actor,'agent.document.'||route_,key_,h,response);RETURN response;
END$$;
-- Bound tasks must use the package-aware delegated adapter for forward
-- document effects. Legacy human recovery remains available after cancellation.
ALTER FUNCTION recovery_command(text,text,jsonb) RENAME TO recovery_command_phase1;
CREATE FUNCTION recovery_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE r uuid;BEGIN
 PERFORM gate(true);
 IF route_ IN('seed','prepare','overwrite') THEN
  IF route_ IN('seed','prepare') THEN r:=(p->>'root_id')::uuid;
  ELSE SELECT root_id INTO r FROM obligations WHERE tenant_id=current_tenant() AND obligation_id=(p->>'obligation_id')::uuid;END IF;
  IF EXISTS(SELECT FROM agent_task_bindings WHERE tenant_id=current_tenant() AND root_id=r) THEN PERFORM fail('UNREGISTERED_EXECUTION_PATH'); END IF;
 END IF;
 RETURN recovery_command_phase1(route_,key_,p);
END$$;
REVOKE ALL ON FUNCTION recovery_command_phase1(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_recovery;
REVOKE ALL ON FUNCTION recovery_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION recovery_command(text,text,jsonb) TO steerarco_api,steerarco_recovery;

DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['agent_initialization_plans','agent_execution_plans','agent_execution_approvals'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=current_tenant()) WITH CHECK (tenant_id=current_tenant())',n);
 EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
END LOOP;END$$;
REVOKE ALL ON FUNCTION agent_document_authority(uuid,uuid,uuid,uuid,text),agent_document_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_document_command(text,text,jsonb) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('015_delegated_documents');
COMMIT;
