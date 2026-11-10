-- C7: installed compatibility is checked before final consumption. Started work
-- retains its exact request and pinned verifier; upgrades never prove no effect.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE evaluation_runtime_policy (
 tenant_id uuid PRIMARY KEY REFERENCES tenants, adapter_digest digest256 NOT NULL,
 verifier_digest digest256 NOT NULL, revision bigint NOT NULL DEFAULT 1);
CREATE TABLE runtime_configuration_events (
 tenant_id uuid NOT NULL REFERENCES tenants, event_id uuid NOT NULL DEFAULT gen_random_uuid(),
 actor_id uuid NOT NULL, adapter_digest digest256 NOT NULL, verifier_digest digest256 NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,event_id));
CREATE TABLE bundle_reprepare_authorizations (
 tenant_id uuid NOT NULL, old_bundle_id uuid NOT NULL, new_root_id uuid NOT NULL, new_scope_id uuid NOT NULL,
 actor_id uuid NOT NULL, entitlement_revision bigint NOT NULL, expires_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,old_bundle_id), FOREIGN KEY(tenant_id,old_bundle_id) REFERENCES execution_bundles,
 FOREIGN KEY(tenant_id,new_root_id,new_scope_id) REFERENCES scopes(tenant_id,root_id,scope_id));
CREATE TABLE entitlement_rebindings (
 tenant_id uuid NOT NULL, intent_id uuid NOT NULL, old_bundle_id uuid NOT NULL, new_bundle_id uuid NOT NULL,
 old_operation_id uuid NOT NULL, new_operation_id uuid NOT NULL, actor_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,old_bundle_id),
 FOREIGN KEY(tenant_id,intent_id) REFERENCES refund_entitlements,
 FOREIGN KEY(tenant_id,new_bundle_id) REFERENCES execution_bundles);
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['evaluation_runtime_policy','runtime_configuration_events','bundle_reprepare_authorizations','entitlement_rebindings'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
  IF n<>'evaluation_runtime_policy' THEN EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n); END IF;
 END LOOP;
END$$;

CREATE FUNCTION evaluation_runtime_configure(adapter_ text,verifier_ text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships;BEGIN
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 INSERT INTO evaluation_runtime_policy VALUES(current_tenant(),adapter_,verifier_,1)
  ON CONFLICT(tenant_id) DO UPDATE SET adapter_digest=EXCLUDED.adapter_digest,verifier_digest=EXCLUDED.verifier_digest,revision=evaluation_runtime_policy.revision+1;
 INSERT INTO runtime_configuration_events(tenant_id,actor_id,adapter_digest,verifier_digest) VALUES(current_tenant(),current_principal(),adapter_,verifier_);
END$$;

CREATE FUNCTION require_bundle_runtime(body_ jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE cfg evaluation_runtime_policy; x jsonb;BEGIN
 SELECT * INTO cfg FROM evaluation_runtime_policy WHERE tenant_id=current_tenant() FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('RUNTIME_NOT_CONFIGURED'); END IF;
 FOR x IN SELECT value FROM jsonb_array_elements(body_->'effects') LOOP
  IF x->'request'->>'adapter_digest' IS DISTINCT FROM cfg.adapter_digest OR x->'request'->>'verifier_digest' IS DISTINCT FROM cfg.verifier_digest THEN PERFORM fail('ADAPTER_REPREPARATION_REQUIRED'); END IF;
 END LOOP;
END$$;

-- Only an explicitly authorized, wholly unstarted occurrence may change its
-- prepared binding. The stable business key and intent_id never change.
CREATE OR REPLACE FUNCTION consumed_identity_tombstone() RETURNS trigger LANGUAGE plpgsql
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF TG_TABLE_NAME='refund_entitlements' AND TG_OP='UPDATE' AND OLD.consumed_at IS NULL AND NEW.consumed_at IS NULL
  AND (to_jsonb(NEW)-ARRAY['root_id','bundle_id','operation_id','account_revision','charge_revision','workflow_digest'])=(to_jsonb(OLD)-ARRAY['root_id','bundle_id','operation_id','account_revision','charge_revision','workflow_digest']) THEN
  IF EXISTS(SELECT FROM bundle_reprepare_authorizations a JOIN memberships m ON m.tenant_id=a.tenant_id AND m.principal_id=a.actor_id
   WHERE a.tenant_id=OLD.tenant_id AND a.old_bundle_id=OLD.bundle_id AND a.new_root_id=NEW.root_id AND a.expires_at>clock_timestamp()
   AND m.principal_kind='HUMAN' AND m.revoked_at IS NULL AND m.revision=a.entitlement_revision)
   AND NOT EXISTS(SELECT FROM operations o JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=OLD.tenant_id AND e.bundle_id=OLD.bundle_id AND (o.attempt_count<>0 OR o.state<>'CANCELLED_NO_ATTEMPT')) THEN RETURN NEW; END IF;
 END IF;
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-'consumed_at') IS DISTINCT FROM (to_jsonb(OLD)-'consumed_at') OR OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL THEN PERFORM fail('IDENTITY_TOMBSTONE_IMMUTABLE'); END IF;
 RETURN NEW;
END$$;

ALTER FUNCTION bundle_snapshot(uuid) RENAME TO bundle_snapshot_pre_compatibility;
REVOKE ALL ON FUNCTION bundle_snapshot_pre_compatibility(uuid) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 RETURN bundle_snapshot_pre_compatibility(id)||jsonb_build_object(
  'runtime',(SELECT to_jsonb(x) FROM evaluation_runtime_policy x WHERE tenant_id=current_tenant()),
  'reprepared_as',(SELECT new_bundle_id FROM entitlement_rebindings WHERE tenant_id=current_tenant() AND old_bundle_id=id));
END$$;

ALTER FUNCTION bundle_command(text,text,jsonb) RENAME TO bundle_command_pre_compatibility;
REVOKE ALL ON FUNCTION bundle_command_pre_compatibility(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; b execution_bundles; e refund_entitlements; o operations; cfg evaluation_runtime_policy;
 authorization_ bundle_reprepare_authorizations; identity_ jsonb; old command_dedup; h text; result jsonb; x record; new_op uuid;
BEGIN
 m:=gate();
 IF route_ IN('prepare','admit','observation_admit') THEN PERFORM bundle_broker(); END IF;
 IF route_='prepare' THEN PERFORM require_bundle_runtime(p->'body'); END IF;
 IF route_='admit' THEN
  SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid;
  IF o.attempt_count=0 THEN
   SELECT * INTO cfg FROM evaluation_runtime_policy WHERE tenant_id=t FOR SHARE;
   IF cfg.tenant_id IS NULL OR p->>'adapter_digest' IS DISTINCT FROM cfg.adapter_digest OR p->>'verifier_digest' IS DISTINCT FROM cfg.verifier_digest
    OR o.manifest->'request'->>'adapter_digest' IS DISTINCT FROM cfg.adapter_digest OR o.manifest->'request'->>'verifier_digest' IS DISTINCT FROM cfg.verifier_digest THEN PERFORM fail('ADAPTER_REPREPARATION_REQUIRED'); END IF;
  END IF;
 ELSIF route_='observation_admit' THEN
  SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid;
  IF p->>'verifier_digest' IS DISTINCT FROM o.manifest->'request'->>'verifier_digest' THEN PERFORM fail('PINNED_VERIFIER_REQUIRED'); END IF;
 END IF;
 IF route_ NOT IN('authorize_reprepare','reprepare') THEN
  result:=bundle_command_pre_compatibility(route_,key_,p);
  IF route_='admit' AND result->>'fresh'='true' THEN
   -- The installed simulator profile admits one primary mutation and one
   -- bounded verification read. Replays charge neither again.
   IF o.manifest->'request'->>'verification_reads' IS DISTINCT FROM '1' OR o.manifest->'request'->>'verification_request_bytes' IS DISTINCT FROM '256' THEN PERFORM fail('UNQUALIFIED_VERIFICATION_COST'); END IF;
   PERFORM ledger_charge(t,o.scope_id,'read_calls',1);
   PERFORM ledger_charge(t,o.scope_id,'attempt_calls',1);
   PERFORM ledger_charge(t,o.scope_id,'app_egress_bytes',256);
  END IF;
  RETURN result;
 END IF;
 IF route_='reprepare' THEN PERFORM bundle_broker();
 ELSIF m.principal_kind<>'HUMAN' OR m.role<>'owner' OR NOT pg_has_role(session_user,'steerarco_api','member') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('compatibility-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'compat.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='compat.'||route_ AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN old.response_reference;
 END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'old_bundle_id')::uuid;
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=t AND bundle_id=b.bundle_id;
 IF e.intent_id IS NULL OR e.consumed_at IS NOT NULL THEN PERFORM fail('CONSUMED_INTENT_CANNOT_REPREPARE'); END IF;
 PERFORM 1 FROM roots WHERE tenant_id=t AND root_id IN(b.root_id,(p->>'root_id')::uuid) ORDER BY root_id FOR UPDATE;
 PERFORM lock_chain(t,b.root_id,b.scope_id);
 PERFORM lock_chain(t,(p->>'root_id')::uuid,(p->>'scope_id')::uuid);
 IF EXISTS(SELECT FROM operations o2 JOIN bundle_effects be USING(tenant_id,operation_id) WHERE be.tenant_id=t AND be.bundle_id=b.bundle_id AND o2.attempt_count<>0) THEN PERFORM fail('CONSUMED_INTENT_CANNOT_REPREPARE'); END IF;
 IF route_='authorize_reprepare' THEN
  IF (SELECT count(*) FROM roots WHERE tenant_id=t AND root_id IN(b.root_id,(p->>'root_id')::uuid) AND owner_id=current_principal())<>2 THEN PERFORM fail('POLICY_DENIED'); END IF;
  INSERT INTO bundle_reprepare_authorizations VALUES(t,b.bundle_id,(p->>'root_id')::uuid,(p->>'scope_id')::uuid,current_principal(),m.revision,clock_timestamp()+interval '15 minutes') RETURNING to_jsonb(bundle_reprepare_authorizations.*) INTO result;
 ELSE
  SELECT * INTO authorization_ FROM bundle_reprepare_authorizations WHERE tenant_id=t AND old_bundle_id=b.bundle_id;
  IF NOT FOUND OR authorization_.new_root_id<>(p->>'root_id')::uuid OR authorization_.new_scope_id<>(p->>'scope_id')::uuid OR authorization_.expires_at<=clock_timestamp()
   OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=authorization_.actor_id AND principal_kind='HUMAN' AND revoked_at IS NULL AND revision=authorization_.entitlement_revision) THEN PERFORM fail('REPREPARATION_AUTHORIZATION_REQUIRED'); END IF;
  PERFORM require_bundle_runtime(p->'body');
  identity_:=payment_identity(t,p->'body'->'context');
  IF identity_->>'canonical_account' IS DISTINCT FROM e.canonical_account OR identity_->>'environment' IS DISTINCT FROM e.environment
   OR identity_->>'canonical_charge' IS DISTINCT FROM e.canonical_charge OR identity_->>'policy_slot' IS DISTINCT FROM e.policy_slot THEN PERFORM fail('CANONICAL_IDENTITY_IMMUTABLE'); END IF;
  FOR x IN SELECT o2.* FROM operations o2 JOIN bundle_effects be USING(tenant_id,operation_id) WHERE be.tenant_id=t AND be.bundle_id=b.bundle_id ORDER BY operation_id LOOP
   IF x.state IN('PROPOSED','RESERVED','DISPATCH_COMMITTED') THEN
    PERFORM ledger_settle(t,x.operation_id,NULL,false);
    UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=x.operation_id;
   END IF;
  END LOOP;
  -- Trusted preparation stays broker-only, and no approval is copied.
  result:=bundle_command_pre_identity('prepare',key_,p-'old_bundle_id');
  SELECT operation_id INTO new_op FROM bundle_effects WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid AND role='refund';
  UPDATE refund_entitlements SET root_id=(p->>'root_id')::uuid,bundle_id=(p->>'bundle_id')::uuid,operation_id=new_op,
   account_revision=quantity(identity_->>'account_revision'),charge_revision=quantity(identity_->>'charge_revision'),
   workflow_digest=kernel_semantic_digest('workflow-reference',jsonb_build_object('name',p->'body'->>'workflow','version','1')) WHERE tenant_id=t AND intent_id=e.intent_id;
  INSERT INTO entitlement_rebindings(tenant_id,intent_id,old_bundle_id,new_bundle_id,old_operation_id,new_operation_id,actor_id)
   VALUES(t,e.intent_id,b.bundle_id,(p->>'bundle_id')::uuid,e.operation_id,new_op,authorization_.actor_id);
  PERFORM append_event(t,b.root_id,'bundle.reprepared',jsonb_build_object('new_bundle_id',p->>'bundle_id','intent_id',e.intent_id));
  result:=bundle_snapshot((p->>'bundle_id')::uuid);
 END IF;
 INSERT INTO command_dedup VALUES(t,current_principal(),'compat.'||route_,key_,h,result);
 RETURN result;
END$$;
REVOKE ALL ON FUNCTION evaluation_runtime_configure(text,text),require_bundle_runtime(jsonb),bundle_snapshot(uuid),bundle_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evaluation_runtime_configure(text,text) TO steerarco_api;
GRANT EXECUTE ON FUNCTION bundle_snapshot(uuid),bundle_command(text,text,jsonb) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('028_runtime_compatibility',now());
COMMIT;
