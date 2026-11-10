-- C5: stable provider business identity and operation-scoped evidence tokens.
BEGIN;
SET search_path=steerarco,pg_catalog;

CREATE TABLE payment_account_aliases (
 tenant_id uuid NOT NULL REFERENCES tenants, environment text NOT NULL,
 alias text NOT NULL, canonical_account text NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 valid_until timestamptz NOT NULL, PRIMARY KEY(tenant_id,environment,alias));
CREATE TABLE payment_charge_aliases (
 tenant_id uuid NOT NULL REFERENCES tenants, environment text NOT NULL,
 canonical_account text NOT NULL, alias text NOT NULL, canonical_charge text NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), valid_until timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,environment,canonical_account,alias));
CREATE TABLE refund_entitlements (
 tenant_id uuid NOT NULL, intent_id uuid NOT NULL, canonical_account text NOT NULL,
 environment text NOT NULL, canonical_charge text NOT NULL, policy_slot text NOT NULL,
 root_id uuid NOT NULL, bundle_id uuid NOT NULL, operation_id uuid NOT NULL,
 account_revision bigint NOT NULL, charge_revision bigint NOT NULL,
 workflow_digest digest256 NOT NULL, consumed_at timestamptz,
 PRIMARY KEY(tenant_id,intent_id), UNIQUE(tenant_id,canonical_account,environment,canonical_charge,policy_slot),
 UNIQUE(tenant_id,bundle_id), UNIQUE(tenant_id,operation_id),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE effect_resume_tokens (
 tenant_id uuid NOT NULL, token_id uuid NOT NULL, root_id uuid NOT NULL,
 workflow_digest digest256 NOT NULL, intent_id uuid NOT NULL,
 operation_id uuid NOT NULL, target_operation_id uuid NOT NULL, evidence_digest digest256 NOT NULL,
 consumed_at timestamptz,
 PRIMARY KEY(tenant_id,token_id), UNIQUE(tenant_id,target_operation_id),
 FOREIGN KEY(tenant_id,intent_id) REFERENCES refund_entitlements,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,target_operation_id) REFERENCES operations);
CREATE INDEX evidence_resume_identity ON effect_resume_tokens(tenant_id,root_id,workflow_digest,intent_id,operation_id);
CREATE INDEX observation_operation_identity ON bundle_observations(tenant_id,bundle_id,operation_id);

CREATE FUNCTION stable_payment_alias() RETURNS trigger LANGUAGE plpgsql
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-ARRAY['revision','valid_until']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['revision','valid_until'])
  OR NEW.revision<OLD.revision THEN PERFORM fail('CANONICAL_IDENTITY_IMMUTABLE'); END IF;
 RETURN NEW;
END$$;
CREATE FUNCTION consumed_identity_tombstone() RETURNS trigger LANGUAGE plpgsql
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-'consumed_at') IS DISTINCT FROM (to_jsonb(OLD)-'consumed_at')
  OR OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL THEN PERFORM fail('IDENTITY_TOMBSTONE_IMMUTABLE'); END IF;
 RETURN NEW;
END$$;
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['payment_account_aliases','payment_charge_aliases','refund_entitlements','effect_resume_tokens'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['payment_account_aliases','payment_charge_aliases'] LOOP
  EXECUTE format('CREATE TRIGGER stable_identity BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION stable_payment_alias()',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['refund_entitlements','effect_resume_tokens'] LOOP
  EXECUTE format('CREATE TRIGGER identity_tombstone BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION consumed_identity_tombstone()',n);
 END LOOP;
END$$;

-- Only a reviewed broker adapter writes provider-observed aliases. This is
-- evidence, not authority to spend. Canonical identities cannot be remapped.
CREATE FUNCTION payment_resolution_record(p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE a text; t uuid:=current_tenant();BEGIN
 PERFORM bundle_broker();
 IF p->>'environment' IS DISTINCT FROM 'simulator' OR p->>'qualification' IS DISTINCT FROM 'SIMULATOR'
  OR coalesce(length(p->>'canonical_account'),0) NOT BETWEEN 1 AND 256 OR coalesce(length(p->>'canonical_charge'),0) NOT BETWEEN 1 AND 256
  OR jsonb_typeof(p->'account_aliases') IS DISTINCT FROM 'array' OR jsonb_array_length(p->'account_aliases') NOT BETWEEN 1 AND 16
  OR jsonb_typeof(p->'charge_aliases') IS DISTINCT FROM 'array' OR jsonb_array_length(p->'charge_aliases') NOT BETWEEN 1 AND 16
  OR (p->>'valid_until')::timestamptz<=clock_timestamp() OR (p->>'valid_until')::timestamptz>clock_timestamp()+interval '15 minutes'
  THEN PERFORM fail('UNQUALIFIED_IDENTITY_RESOLUTION'); END IF;
 FOR a IN SELECT value FROM jsonb_array_elements_text(p->'account_aliases') ORDER BY value LOOP
  IF length(a) NOT BETWEEN 1 AND 256 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  INSERT INTO payment_account_aliases VALUES(t,p->>'environment',a,p->>'canonical_account',quantity(p->>'account_revision'),(p->>'valid_until')::timestamptz)
   ON CONFLICT(tenant_id,environment,alias) DO UPDATE SET canonical_account=EXCLUDED.canonical_account,revision=EXCLUDED.revision,valid_until=EXCLUDED.valid_until;
 END LOOP;
 FOR a IN SELECT value FROM jsonb_array_elements_text(p->'charge_aliases') ORDER BY value LOOP
  IF length(a) NOT BETWEEN 1 AND 256 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  INSERT INTO payment_charge_aliases VALUES(t,p->>'environment',p->>'canonical_account',a,p->>'canonical_charge',quantity(p->>'charge_revision'),(p->>'valid_until')::timestamptz)
   ON CONFLICT(tenant_id,environment,canonical_account,alias) DO UPDATE SET canonical_charge=EXCLUDED.canonical_charge,revision=EXCLUDED.revision,valid_until=EXCLUDED.valid_until;
 END LOOP;
END$$;

CREATE FUNCTION payment_identity(t uuid,c jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE a payment_account_aliases; q payment_charge_aliases;BEGIN
 SELECT * INTO a FROM payment_account_aliases WHERE tenant_id=t AND environment=c->>'environment' AND alias=c->>'account' FOR SHARE;
 IF NOT FOUND OR a.valid_until<=clock_timestamp() THEN PERFORM fail('ACCOUNT_IDENTITY_UNRESOLVED'); END IF;
 SELECT * INTO q FROM payment_charge_aliases WHERE tenant_id=t AND environment=a.environment AND canonical_account=a.canonical_account AND alias=c->>'charge' FOR SHARE;
 IF NOT FOUND OR q.valid_until<=clock_timestamp() THEN PERFORM fail('CHARGE_IDENTITY_UNRESOLVED'); END IF;
 RETURN jsonb_build_object('canonical_account',a.canonical_account,'environment',a.environment,'canonical_charge',q.canonical_charge,
  'account_revision',a.revision::text,'charge_revision',q.revision::text,'policy_slot',c->>'policy_slot');
END$$;

ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_identity;
CREATE FUNCTION bundle_gate(b execution_bundles, approved boolean DEFAULT true) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE identity_ jsonb; entitlement_ refund_entitlements;BEGIN
 PERFORM bundle_gate_pre_identity(b,approved);
 IF approved THEN
  identity_:=payment_identity(b.tenant_id,b.body->'context');
  SELECT * INTO entitlement_ FROM refund_entitlements WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
  IF NOT FOUND THEN PERFORM fail('IDENTITY_REPREPARATION_REQUIRED'); END IF;
  IF entitlement_.canonical_account IS DISTINCT FROM identity_->>'canonical_account'
   OR entitlement_.canonical_charge IS DISTINCT FROM identity_->>'canonical_charge'
   OR entitlement_.account_revision<>quantity(identity_->>'account_revision')
   OR entitlement_.charge_revision<>quantity(identity_->>'charge_revision') THEN PERFORM fail('IDENTITY_VERSION_CHANGED'); END IF;
 END IF;
END$$;

ALTER FUNCTION bundle_snapshot(uuid) RENAME TO bundle_snapshot_pre_identity;
REVOKE ALL ON FUNCTION bundle_snapshot_pre_identity(uuid) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE result jsonb; entitlement_ refund_entitlements;BEGIN
 result:=bundle_snapshot_pre_identity(id);
 SELECT * INTO entitlement_ FROM refund_entitlements WHERE tenant_id=current_tenant() AND bundle_id=id;
 RETURN result||jsonb_build_object('entitlement',to_jsonb(entitlement_),
  'resume_tokens',(SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') FROM effect_resume_tokens x WHERE tenant_id=current_tenant() AND intent_id=entitlement_.intent_id));
END$$;

CREATE FUNCTION create_issuance_resume_token() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE e refund_entitlements; target uuid;BEGIN
 IF NEW.body->>'state'='ISSUED' THEN
  SELECT * INTO e FROM refund_entitlements WHERE tenant_id=NEW.tenant_id AND bundle_id=NEW.bundle_id AND operation_id=NEW.operation_id;
  IF NOT FOUND THEN PERFORM fail('IDENTITY_REPREPARATION_REQUIRED'); END IF;
  SELECT operation_id INTO target FROM bundle_effects WHERE tenant_id=NEW.tenant_id AND bundle_id=NEW.bundle_id AND role='notice';
  IF target IS NOT NULL THEN
   INSERT INTO effect_resume_tokens VALUES(NEW.tenant_id,gen_random_uuid(),e.root_id,e.workflow_digest,e.intent_id,e.operation_id,target,NEW.digest,NULL)
    ON CONFLICT(tenant_id,target_operation_id) DO NOTHING;
  END IF;
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER issuance_resume AFTER INSERT ON bundle_observations FOR EACH ROW EXECUTE FUNCTION create_issuance_resume_token();

ALTER FUNCTION bundle_command(text,text,jsonb) RENAME TO bundle_command_pre_identity;
REVOKE ALL ON FUNCTION bundle_command_pre_identity(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); identity_ jsonb; result jsonb; b execution_bundles;
 e refund_entitlements; resume_ effect_resume_tokens; op uuid; role_ text;
BEGIN
 IF route_='prepare' THEN
  PERFORM bundle_broker(); identity_:=payment_identity(t,p->'body'->'context');
  IF NOT EXISTS(SELECT FROM tenants t_ JOIN policy_versions v ON v.tenant_id=t_.tenant_id AND v.epoch=t_.policy_epoch
   WHERE t_.tenant_id=t AND v.body->'evaluation_policy_slots' ? (identity_->>'policy_slot')) THEN PERFORM fail('POLICY_SLOT_DENIED'); END IF;
  -- One canonical business-key mutex precedes root/ancestor accounting locks.
  -- Different connector aliases and roots serialize on exactly the same key.
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||canonical_json(identity_ - ARRAY['account_revision','charge_revision']),17));
  SELECT * INTO e FROM refund_entitlements WHERE tenant_id=t AND canonical_account=identity_->>'canonical_account'
   AND environment=identity_->>'environment' AND canonical_charge=identity_->>'canonical_charge' AND policy_slot=identity_->>'policy_slot';
  IF FOUND AND e.bundle_id<>(p->>'bundle_id')::uuid THEN PERFORM fail('INTENT_ALREADY_CLAIMED'); END IF;
  result:=bundle_command_pre_identity(route_,key_,p);
  IF e.intent_id IS NULL THEN
   SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
   SELECT operation_id INTO op FROM bundle_effects WHERE tenant_id=t AND bundle_id=b.bundle_id AND role='refund';
   INSERT INTO refund_entitlements VALUES(t,gen_random_uuid(),identity_->>'canonical_account',identity_->>'environment',identity_->>'canonical_charge',identity_->>'policy_slot',
    b.root_id,b.bundle_id,op,quantity(identity_->>'account_revision'),quantity(identity_->>'charge_revision'),
    kernel_semantic_digest('workflow-reference',jsonb_build_object('name',b.body->>'workflow','version','1')),NULL);
  END IF;
  RETURN bundle_snapshot((p->>'bundle_id')::uuid);
 END IF;
 result:=bundle_command_pre_identity(route_,key_,p);
 IF route_='admit' AND result->>'fresh'='true' THEN
  SELECT * INTO e FROM refund_entitlements WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
  SELECT role INTO role_ FROM bundle_effects WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid;
  IF role_='refund' THEN
   IF e.consumed_at IS NOT NULL THEN PERFORM fail('INTENT_ALREADY_CONSUMED'); END IF;
   UPDATE refund_entitlements SET consumed_at=clock_timestamp() WHERE tenant_id=t AND intent_id=e.intent_id;
  ELSE
   SELECT * INTO resume_ FROM effect_resume_tokens WHERE tenant_id=t AND token_id=(p->>'resume_token')::uuid FOR UPDATE;
   IF NOT FOUND OR resume_.root_id<>e.root_id OR resume_.workflow_digest<>e.workflow_digest OR resume_.intent_id<>e.intent_id
    OR resume_.operation_id<>e.operation_id OR resume_.target_operation_id<>(p->>'operation_id')::uuid
    THEN PERFORM fail('RESUME_TOKEN_BINDING_MISMATCH'); END IF;
   IF resume_.consumed_at IS NOT NULL THEN PERFORM fail('RESUME_TOKEN_CONSUMED'); END IF;
   UPDATE effect_resume_tokens SET consumed_at=clock_timestamp() WHERE tenant_id=t AND token_id=resume_.token_id;
  END IF;
 END IF;
 RETURN result;
END$$;

REVOKE ALL ON FUNCTION stable_payment_alias(),consumed_identity_tombstone(),payment_resolution_record(jsonb),payment_identity(uuid,jsonb),
 bundle_gate_pre_identity(execution_bundles,boolean),bundle_gate(execution_bundles,boolean),bundle_snapshot(uuid),create_issuance_resume_token(),bundle_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION payment_resolution_record(jsonb) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION bundle_snapshot(uuid),bundle_command(text,text,jsonb) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('026_entitlement_identity',now());
COMMIT;
