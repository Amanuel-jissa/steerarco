-- Fresh complete payment predicates and bounded, non-resending notice recovery.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE payment_eligibility (
 tenant_id uuid NOT NULL, environment text NOT NULL, canonical_account text NOT NULL, canonical_charge text NOT NULL,
 sequence bigint NOT NULL CHECK(sequence>0), body jsonb NOT NULL, digest digest256 NOT NULL,
 valid_until timestamptz NOT NULL, conflicted boolean NOT NULL DEFAULT false,
 PRIMARY KEY(tenant_id,environment,canonical_account,canonical_charge));
CREATE TABLE payment_eligibility_history (
 tenant_id uuid NOT NULL, event_id uuid NOT NULL DEFAULT gen_random_uuid(), environment text NOT NULL,
 canonical_account text NOT NULL, canonical_charge text NOT NULL, body jsonb NOT NULL,
 digest digest256 NOT NULL, conflict boolean NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,event_id));
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['payment_eligibility','payment_eligibility_history'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON payment_eligibility_history FOR EACH ROW EXECUTE FUNCTION immutable_row();

ALTER FUNCTION payment_resolution_record(jsonb) RENAME TO payment_resolution_record_pre_eligibility;
REVOKE ALL ON FUNCTION payment_resolution_record_pre_eligibility(jsonb) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION payment_resolution_record(p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE old payment_eligibility; body_ jsonb:=p->'eligibility'; h text; seq bigint; conflict_ boolean:=false; expiry timestamptz;BEGIN
 PERFORM payment_resolution_record_pre_eligibility(p);
 IF body_ IS NULL THEN RETURN; END IF; -- pinned legacy alias-only evidence
 IF NOT body_ ?& ARRAY['currency','refundable_minor','sequence','complete','valid_until'] OR (body_-ARRAY['currency','refundable_minor','sequence','complete','valid_until'])<>'{}'
  OR jsonb_typeof(body_->'complete') IS DISTINCT FROM 'boolean' OR NOT EXISTS(SELECT FROM currency_catalog WHERE currency=body_->>'currency') THEN PERFORM fail('INVALID_PAYMENT_EVIDENCE'); END IF;
 PERFORM quantity(body_->>'refundable_minor'); seq:=quantity(body_->>'sequence'); expiry:=(body_->>'valid_until')::timestamptz;
 IF seq<1 OR expiry IS NULL OR expiry<=clock_timestamp() OR expiry>clock_timestamp()+interval '2 minutes' THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
 h:=kernel_semantic_digest('payment-eligibility',body_-'valid_until');
 SELECT * INTO old FROM payment_eligibility WHERE tenant_id=current_tenant() AND environment=p->>'environment' AND canonical_account=p->>'canonical_account' AND canonical_charge=p->>'canonical_charge' FOR UPDATE;
 IF FOUND THEN
  IF seq<old.sequence THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
  conflict_:=seq=old.sequence AND h<>old.digest;
  IF conflict_ THEN UPDATE payment_eligibility SET conflicted=true WHERE tenant_id=old.tenant_id AND environment=old.environment AND canonical_account=old.canonical_account AND canonical_charge=old.canonical_charge;
  ELSE UPDATE payment_eligibility SET sequence=seq,body=body_-'valid_until',digest=h,valid_until=expiry
   WHERE tenant_id=old.tenant_id AND environment=old.environment AND canonical_account=old.canonical_account AND canonical_charge=old.canonical_charge; END IF;
 ELSE
  INSERT INTO payment_eligibility VALUES(current_tenant(),p->>'environment',p->>'canonical_account',p->>'canonical_charge',seq,body_-'valid_until',h,expiry,false);
 END IF;
 INSERT INTO payment_eligibility_history(tenant_id,environment,canonical_account,canonical_charge,body,digest,conflict)
  VALUES(current_tenant(),p->>'environment',p->>'canonical_account',p->>'canonical_charge',body_,h,conflict_);
END$$;

CREATE FUNCTION check_payment_eligibility(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE identity_ jsonb; fact payment_eligibility;BEGIN
 identity_:=payment_identity(b.tenant_id,b.body->'context');
 SELECT * INTO fact FROM payment_eligibility WHERE tenant_id=b.tenant_id AND environment=identity_->>'environment'
  AND canonical_account=identity_->>'canonical_account' AND canonical_charge=identity_->>'canonical_charge' FOR SHARE;
 IF NOT FOUND OR fact.valid_until<=clock_timestamp() THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
 IF fact.conflicted THEN PERFORM fail('PAYMENT_EVIDENCE_CONFLICT'); END IF;
 IF fact.body->>'complete' IS DISTINCT FROM 'true' THEN PERFORM fail('INCOMPLETE_PAYMENT_EVIDENCE'); END IF;
 IF fact.body->>'currency' IS DISTINCT FROM b.body->'context'->>'currency' OR quantity(fact.body->>'refundable_minor')<quantity(b.body->'context'->>'amount_minor') THEN PERFORM fail('PAYMENT_PREDICATE_FALSE'); END IF;
END$$;
ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_eligibility;
REVOKE ALL ON FUNCTION bundle_gate_pre_eligibility(execution_bundles,boolean) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_gate(b execution_bundles,approved boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM bundle_gate_pre_eligibility(b,approved);
 IF b.body->>'workflow' LIKE 'published:%' AND NOT EXISTS(SELECT FROM operations o JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=b.tenant_id AND e.bundle_id=b.bundle_id AND e.role='refund' AND o.attempt_count=1)
  THEN PERFORM check_payment_eligibility(b); END IF;
END$$;

-- These read grants target original exact identities. Neither Stop nor a lost
-- primary reply silently converts absence into no effect or replenishes rights.
CREATE FUNCTION evaluation_recovery_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); b execution_bundles; o operations; m memberships; old command_dedup;
 h text; result jsonb; count_ bigint;BEGIN
 IF route_='close_notice_unknown' THEN PERFORM require_authority(); m:=gate(true);
 ELSE PERFORM bundle_broker(); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p) IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'evaluation.'||route_||key_,0));
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
 IF NOT FOUND OR NOT can_read_root(b.root_id) THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM lock_chain(t,b.root_id,b.scope_id);
 h:=kernel_semantic_digest('evaluation-recovery-'||route_,p);
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='evaluation.'||route_ AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN jsonb_build_object('admitted',false,'snapshot',bundle_snapshot(b.bundle_id));
 END IF;
 SELECT o_.* INTO o FROM operations o_ JOIN bundle_effects e USING(tenant_id,operation_id) WHERE e.tenant_id=t AND e.bundle_id=b.bundle_id
  AND e.role=CASE route_ WHEN 'payment_refresh_admit' THEN 'refund' ELSE 'notice' END FOR UPDATE OF o_;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF route_ IN('payment_refresh_admit','notice_read_admit') THEN
  IF (p-ARRAY['bundle_id','verifier_digest'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  IF p->>'verifier_digest' IS DISTINCT FROM o.manifest->'request'->>'verifier_digest' THEN PERFORM fail('PINNED_VERIFIER_REQUIRED'); END IF;
  IF route_='payment_refresh_admit' AND (o.attempt_count<>0 OR o.state NOT IN('PROPOSED','RESERVED')) THEN PERFORM fail('INVOCATION_CONSUMED'); END IF;
  IF route_='notice_read_admit' AND o.attempt_count<>1 THEN PERFORM fail('OBSERVATION_DENIED'); END IF;
  SELECT count(*) INTO count_ FROM events WHERE tenant_id=t AND root_id=b.root_id AND kind='evaluation.'||route_;
  IF count_>=8 THEN PERFORM fail('OBSERVATION_LIMIT'); END IF;
  IF b.body->>'workflow' LIKE 'published:%' THEN PERFORM workflow_capacity(b,'{"read_calls":"1","attempt_calls":"1","app_egress_bytes":"256"}'); END IF;
  PERFORM ledger_charge(t,b.scope_id,'read_calls',1); PERFORM ledger_charge(t,b.scope_id,'attempt_calls',1); PERFORM ledger_charge(t,b.scope_id,'app_egress_bytes',256);
  PERFORM append_event(t,b.root_id,'evaluation.'||route_,jsonb_build_object('operation_id',o.operation_id,'verifier_digest',p->>'verifier_digest'));
  result:=jsonb_build_object('admitted',true);
 ELSIF route_='notice_record' THEN
  IF (p-ARRAY['bundle_id','operation_id','request_digest','provider_id','verifier_digest','evidence'])<>'{}'
   OR p->>'operation_id' IS DISTINCT FROM o.operation_id::text OR p->>'request_digest' IS DISTINCT FROM o.request_digest
   OR p->>'verifier_digest' IS DISTINCT FROM o.manifest->'request'->>'verifier_digest' OR coalesce(length(p->>'provider_id'),0) NOT BETWEEN 1 AND 256
   OR o.attempt_count<>1 OR p->'evidence'->>'state' IS DISTINCT FROM 'ACCEPTED' THEN PERFORM fail('OBSERVATION_BINDING_MISMATCH'); END IF;
  IF NOT EXISTS(SELECT FROM events WHERE tenant_id=t AND root_id=b.root_id AND kind='evaluation.notice_read_admit') THEN PERFORM fail('INSPECTION_NOT_ADMITTED'); END IF;
  IF EXISTS(SELECT FROM receipts WHERE tenant_id=t AND operation_id=o.operation_id AND kind='ACCEPTED' AND provider_message_id IS DISTINCT FROM p->>'provider_id') THEN
   UPDATE bundle_processing SET incident=true WHERE tenant_id=t AND bundle_id=b.bundle_id;
   PERFORM append_event(t,b.root_id,'bundle.receipt_conflict',p-'evidence');
  ELSIF o.state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT') AND NOT EXISTS(SELECT FROM receipts WHERE tenant_id=t AND operation_id=o.operation_id AND kind='ACCEPTED') THEN
   IF o.state<>'CONSERVATIVE_SPENT' THEN
    PERFORM ledger_settle(t,o.operation_id,NULL,true);
    UPDATE operations SET state='SUCCEEDED' WHERE tenant_id=t AND operation_id=o.operation_id;
    UPDATE attempts SET outcome='ACCEPTED',ended_at=clock_timestamp() WHERE tenant_id=t AND operation_id=o.operation_id AND number=1;
   END IF;
   -- Conservative accounting is terminal. Append the late fact separately,
   -- just as late financial observations preserve prior closure and spend.
   INSERT INTO receipts VALUES(t,gen_random_uuid(),o.operation_id,1,'ACCEPTED',p->>'provider_id',p->'evidence',kernel_semantic_digest('notice-readback',p->'evidence'));
   PERFORM append_event(t,b.root_id,'evaluation.notice_reconciled',jsonb_build_object('operation_id',o.operation_id,'request_digest',o.request_digest));
  END IF;
  result:=jsonb_build_object('snapshot',bundle_snapshot(b.bundle_id));
 ELSIF route_='close_notice_unknown' THEN
  IF (p-ARRAY['bundle_id','exposure_digest','reason'])<>'{}' OR coalesce(length(p->>'reason'),0) NOT BETWEEN 1 AND 1024 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  IF m.role<>'owner' OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' OR NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=b.root_id AND owner_id=current_principal()) THEN PERFORM fail('POLICY_DENIED'); END IF;
  PERFORM financial_lock(t);
  IF p->>'exposure_digest' IS DISTINCT FROM financial_snapshot(b.bundle_id)->>'exposure_digest' THEN PERFORM fail('EXPOSURE_CHANGED'); END IF;
  IF o.state<>'OUTCOME_UNKNOWN' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
  PERFORM ledger_settle(t,o.operation_id,NULL,true);
  UPDATE operations SET state='CONSERVATIVE_SPENT' WHERE tenant_id=t AND operation_id=o.operation_id;
  INSERT INTO bundle_dispositions VALUES(t,b.bundle_id,'CLOSED_UNCERTAIN',current_principal(),p->>'reason',clock_timestamp());
  UPDATE roots SET lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=b.root_id;
  PERFORM authority_audit('evaluation.close_notice_unknown',key_,p);
  PERFORM append_event(t,b.root_id,'evaluation.notice_closed_unknown',jsonb_build_object('operation_id',o.operation_id,'actor_id',current_principal()));
  result:=jsonb_build_object('snapshot',bundle_snapshot(b.bundle_id));
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO command_dedup VALUES(t,current_principal(),'evaluation.'||route_,key_,h,result);
 RETURN result;
END$$;

ALTER FUNCTION bundle_snapshot(uuid) RENAME TO bundle_snapshot_pre_eligibility;
REVOKE ALL ON FUNCTION bundle_snapshot_pre_eligibility(uuid) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE result jsonb; e refund_entitlements;BEGIN
 result:=bundle_snapshot_pre_eligibility(id);
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=current_tenant() AND bundle_id=id;
 RETURN result||jsonb_build_object('payment_evidence',(SELECT to_jsonb(f) FROM payment_eligibility f WHERE tenant_id=e.tenant_id AND environment=e.environment AND canonical_account=e.canonical_account AND canonical_charge=e.canonical_charge),
  'receipts',(SELECT coalesce(jsonb_agg(to_jsonb(r)),'[]') FROM receipts r JOIN bundle_effects be USING(tenant_id,operation_id) WHERE be.tenant_id=e.tenant_id AND be.bundle_id=id));
END$$;
REVOKE ALL ON FUNCTION payment_resolution_record(jsonb),check_payment_eligibility(execution_bundles),bundle_gate(execution_bundles,boolean),evaluation_recovery_command(text,text,jsonb),bundle_snapshot(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION payment_resolution_record(jsonb) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_recovery_command(text,text,jsonb) TO steerarco_broker,steerarco_authority;
GRANT EXECUTE ON FUNCTION bundle_snapshot(uuid) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('033_qualified_recovery',now());
COMMIT;
