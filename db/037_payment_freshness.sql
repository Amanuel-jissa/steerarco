-- REQ-24: source observation time, 30-second initial maximum age. Existing
-- records without a source timestamp must be reread, never inferred fresh.
BEGIN;
SET search_path=steerarco,pg_catalog;
ALTER TABLE payment_eligibility ADD COLUMN observed_at timestamptz;
UPDATE payment_eligibility SET valid_until=least(valid_until,clock_timestamp());

CREATE FUNCTION evaluation_payment_max_age() RETURNS bigint LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE age_ bigint;BEGIN
 SELECT quantity(coalesce(v.body->>'evaluation_payment_max_age_seconds','30')) INTO age_
 FROM policy_versions v JOIN tenants t USING(tenant_id) WHERE t.tenant_id=current_tenant() AND v.epoch=t.policy_epoch;
 IF age_ IS NULL OR age_ NOT BETWEEN 1 AND 120 THEN PERFORM fail('INVALID_EVIDENCE_POLICY'); END IF;
 RETURN age_;
END$$;

CREATE OR REPLACE FUNCTION payment_resolution_record(p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE old payment_eligibility; body_ jsonb:=p->'eligibility'; h text; seq bigint;
 conflict_ boolean:=false; expiry timestamptz; observed_ timestamptz;BEGIN
 PERFORM payment_resolution_record_pre_eligibility(p);
 IF body_ IS NULL THEN RETURN; END IF; -- legacy identity-only resolution
 IF NOT body_ ?& ARRAY['currency','refundable_minor','sequence','complete','observed_at','valid_until']
  OR (body_-ARRAY['currency','refundable_minor','sequence','complete','observed_at','valid_until'])<>'{}'
  OR jsonb_typeof(body_->'complete') IS DISTINCT FROM 'boolean'
  OR NOT EXISTS(SELECT FROM currency_catalog WHERE currency=body_->>'currency') THEN PERFORM fail('INVALID_PAYMENT_EVIDENCE'); END IF;
 PERFORM quantity(body_->>'refundable_minor'); seq:=quantity(body_->>'sequence');
 observed_:=(body_->>'observed_at')::timestamptz; expiry:=(body_->>'valid_until')::timestamptz;
 IF observed_ IS NULL OR observed_>clock_timestamp() OR seq<1 OR expiry IS NULL
  OR expiry>observed_+interval '2 minutes' THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
 expiry:=least(expiry,observed_+evaluation_payment_max_age()*interval '1 second');
 IF expiry<=clock_timestamp() THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
 -- Re-observing unchanged facts refreshes their time, not their source sequence
 -- or semantic commitment. Conflicting same-sequence facts stay conflicted.
 h:=kernel_semantic_digest('payment-eligibility',body_-ARRAY['valid_until','observed_at']);
 SELECT * INTO old FROM payment_eligibility WHERE tenant_id=current_tenant() AND environment=p->>'environment'
  AND canonical_account=p->>'canonical_account' AND canonical_charge=p->>'canonical_charge' FOR UPDATE;
 IF FOUND THEN
  IF seq<old.sequence OR observed_<old.observed_at THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
  conflict_:=seq=old.sequence AND h<>old.digest;
  IF conflict_ THEN UPDATE payment_eligibility SET conflicted=true WHERE tenant_id=old.tenant_id AND environment=old.environment AND canonical_account=old.canonical_account AND canonical_charge=old.canonical_charge;
  ELSE UPDATE payment_eligibility SET sequence=seq,body=body_-ARRAY['valid_until','observed_at'],digest=h,valid_until=expiry,observed_at=observed_
   WHERE tenant_id=old.tenant_id AND environment=old.environment AND canonical_account=old.canonical_account AND canonical_charge=old.canonical_charge; END IF;
 ELSE
  INSERT INTO payment_eligibility VALUES(current_tenant(),p->>'environment',p->>'canonical_account',p->>'canonical_charge',seq,
   body_-ARRAY['valid_until','observed_at'],h,expiry,false,observed_);
 END IF;
 INSERT INTO payment_eligibility_history(tenant_id,environment,canonical_account,canonical_charge,body,digest,conflict)
  VALUES(current_tenant(),p->>'environment',p->>'canonical_account',p->>'canonical_charge',body_||jsonb_build_object('effective_valid_until',expiry),h,conflict_);
END$$;

ALTER FUNCTION check_payment_eligibility(execution_bundles) RENAME TO check_payment_eligibility_pre_age;
REVOKE ALL ON FUNCTION check_payment_eligibility_pre_age(execution_bundles) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION check_payment_eligibility(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE fact payment_eligibility; identity_ jsonb;BEGIN
 PERFORM check_payment_eligibility_pre_age(b);
 identity_:=payment_identity(b.tenant_id,b.body->'context');
 SELECT * INTO fact FROM payment_eligibility WHERE tenant_id=b.tenant_id AND environment=identity_->>'environment'
  AND canonical_account=identity_->>'canonical_account' AND canonical_charge=identity_->>'canonical_charge';
 IF fact.observed_at IS NULL OR fact.observed_at+evaluation_payment_max_age()*interval '1 second'<=clock_timestamp()
  THEN PERFORM fail('STALE_PAYMENT_EVIDENCE'); END IF;
END$$;
REVOKE ALL ON FUNCTION evaluation_payment_max_age(),check_payment_eligibility(execution_bundles) FROM PUBLIC;
CREATE FUNCTION evaluation_payment_evidence_fresh(p jsonb) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 RETURN coalesce((p->>'valid_until')::timestamptz>clock_timestamp()
  AND (p->>'observed_at')::timestamptz+evaluation_payment_max_age()*interval '1 second'>clock_timestamp(),false);
END$$;
REVOKE ALL ON FUNCTION evaluation_payment_evidence_fresh(jsonb) FROM PUBLIC;
DO $$DECLARE definition_ text; before_ text:='fresh_:=coalesce((snap->''payment_evidence''->>''valid_until'')::timestamptz>clock_timestamp(),false);';BEGIN
 definition_:=pg_get_functiondef('steerarco.evaluation_job_snapshot(uuid)'::regprocedure);
 IF (length(definition_)-length(replace(definition_,before_,'')))/length(before_)<>1 THEN PERFORM fail('SCHEMA_VERSION_MISMATCH'); END IF;
 EXECUTE replace(definition_,before_,'fresh_:=evaluation_payment_evidence_fresh(snap->''payment_evidence'');');
END$$;
INSERT INTO schema_migrations VALUES('037_payment_freshness',now());
COMMIT;
