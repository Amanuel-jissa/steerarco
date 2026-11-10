-- Operator-only synthetic fixture controls and unstarted replacement workflow.
-- Fixture controls are unavailable outside the explicitly configured simulator.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE evaluation_fixture_requests (
 tenant_id uuid NOT NULL, request_id uuid NOT NULL DEFAULT gen_random_uuid(), actor_id uuid NOT NULL,
 command_key text NOT NULL, request_digest digest256 NOT NULL, action text NOT NULL, payload jsonb NOT NULL,
 claimed_at timestamptz, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,request_id), UNIQUE(tenant_id,actor_id,command_key));
CREATE TABLE evaluation_replacements (
 tenant_id uuid NOT NULL, root_id uuid NOT NULL, old_bundle_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,root_id), UNIQUE(tenant_id,old_bundle_id),
 FOREIGN KEY(tenant_id,root_id) REFERENCES evaluation_jobs, FOREIGN KEY(tenant_id,old_bundle_id) REFERENCES execution_bundles);
ALTER TABLE evaluation_fixture_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluation_replacements ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON evaluation_fixture_requests,evaluation_replacements FROM PUBLIC;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON evaluation_replacements FOR EACH ROW EXECUTE FUNCTION immutable_row();

-- A new root needs a distinct confirmation challenge even when its reviewed
-- fields equal an earlier unstarted job. Keep the receipt's request digest
-- unchanged, and bind only the confirmation challenge to the new root.
DO $$DECLARE definition_ text; before_ text:='''challenge_digest'',h';BEGIN
 definition_:=pg_get_functiondef('steerarco.evaluation_create_job(text,jsonb)'::regprocedure);
 IF (length(definition_)-length(replace(definition_,before_,'')))/length(before_)<>1 THEN PERFORM fail('SCHEMA_VERSION_MISMATCH'); END IF;
 EXECUTE replace(definition_,before_,'''challenge_digest'',kernel_semantic_digest(''evaluation-confirmation'',jsonb_build_object(''root_id'',id,''request_digest'',h))');
END$$;

-- A configured account can be stopped before its first reservation.
ALTER FUNCTION financial_configure(jsonb) RENAME TO financial_configure_pre_operator;
REVOKE ALL ON FUNCTION financial_configure_pre_operator(jsonb) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION financial_configure(p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM financial_configure_pre_operator(p);
 INSERT INTO payment_account_state(tenant_id,canonical_account,environment)
 SELECT DISTINCT a.tenant_id,a.canonical_account,a.environment FROM payment_account_aliases a JOIN financial_limits l
 ON l.tenant_id=a.tenant_id AND l.dimension_key='account:'||a.environment||':'||a.canonical_account
 WHERE a.tenant_id=current_tenant() ON CONFLICT DO NOTHING;
END$$;
REVOKE ALL ON FUNCTION financial_configure(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION financial_configure(jsonb) TO steerarco_authority;
INSERT INTO payment_account_state(tenant_id,canonical_account,environment)
 SELECT DISTINCT a.tenant_id,a.canonical_account,a.environment FROM payment_account_aliases a JOIN financial_limits l
 ON l.tenant_id=a.tenant_id AND l.dimension_key='account:'||a.environment||':'||a.canonical_account ON CONFLICT DO NOTHING;

CREATE FUNCTION evaluation_fixture_validate(action_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships; j jsonb; o operations; cases_ jsonb;BEGIN
 m:=gate(true);
 IF m.role NOT IN('owner','admin') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true'
  OR NOT EXISTS(SELECT FROM policy_versions v JOIN tenants t USING(tenant_id) WHERE t.tenant_id=current_tenant() AND v.epoch=t.policy_epoch AND v.body->>'evaluation_profile'='SIMULATOR') THEN PERFORM fail('SIMULATOR_OPERATOR_REQUIRED'); END IF;
 IF action_='refresh_cases' AND p='{}' THEN
  cases_:=evaluation_index('cases');
  IF jsonb_array_length(cases_)>100 THEN PERFORM fail('FIXTURE_LIMIT'); END IF;
  RETURN jsonb_build_object('cases',cases_);
 ELSIF action_ IN('fault','processing','payment_balance','read_availability') AND p ? 'root_id' THEN
  j:=evaluation_job((p->>'root_id')::uuid);
  IF action_='payment_balance' THEN
   IF NOT p ?& ARRAY['root_id','refundable_minor'] OR (p-ARRAY['root_id','refundable_minor'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   PERFORM quantity(p->>'refundable_minor');
   RETURN jsonb_build_object('context',j->'context','refundable_minor',p->>'refundable_minor');
  END IF;
  IF action_='read_availability' THEN
   IF NOT p ?& ARRAY['root_id','role','available'] OR (p-ARRAY['root_id','role','available'])<>'{}'
    OR jsonb_typeof(p->'available') IS DISTINCT FROM 'boolean' OR p->>'role' NOT IN('refund','notice') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  ELSIF action_='fault' THEN
   IF NOT p ?& ARRAY['root_id','role','mode'] OR (p-ARRAY['root_id','role','mode'])<>'{}'
    OR p->>'mode' NOT IN('normal','refuse','lose_reply','invalid_receipt') OR p->>'role' NOT IN('refund','notice') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  ELSE
   IF NOT p ?& ARRAY['root_id','state'] OR (p-ARRAY['root_id','state'])<>'{}' OR p->>'state' NOT IN('PENDING','ISSUED','FAILED','UNKNOWN') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  END IF;
  SELECT o_.* INTO o FROM operations o_ JOIN bundle_effects e USING(tenant_id,operation_id)
   WHERE e.tenant_id=current_tenant() AND e.bundle_id=(j->>'bundle_id')::uuid AND e.role=CASE WHEN action_ IN('fault','read_availability') THEN p->>'role' ELSE 'refund' END;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  IF action_='fault' AND o.attempt_count<>0 THEN PERFORM fail('INVOCATION_CONSUMED'); END IF;
  IF action_='processing' AND o.attempt_count<>1 THEN PERFORM fail('ATTEMPT_REQUIRED'); END IF;
  RETURN p||jsonb_build_object('operation_id',o.operation_id);
 END IF;
 PERFORM fail('INVALID_SCHEMA'); RETURN NULL;
END$$;

CREATE FUNCTION evaluation_fixture_request(key_ text,action_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE h text; old evaluation_fixture_requests; result jsonb;BEGIN
 PERFORM require_authority(); PERFORM gate(true);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-fixture',jsonb_build_object('action',action_,'payload',p));
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'fixture'||key_,0));
 SELECT * INTO old FROM evaluation_fixture_requests WHERE tenant_id=current_tenant() AND actor_id=current_principal() AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN jsonb_build_object('fresh',false,'request_id',old.request_id); END IF;
 PERFORM evaluation_fixture_validate(action_,p);
 INSERT INTO evaluation_fixture_requests(tenant_id,actor_id,command_key,request_digest,action,payload) VALUES(current_tenant(),current_principal(),key_,h,action_,p)
  RETURNING jsonb_build_object('fresh',true,'request_id',request_id) INTO result;
 PERFORM authority_audit('evaluation.fixture.'||action_,key_,p);
 RETURN result;
END$$;

CREATE FUNCTION evaluation_fixture_claim(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE q evaluation_fixture_requests; payload_ jsonb;BEGIN
 PERFORM bundle_broker();
 SELECT * INTO q FROM evaluation_fixture_requests WHERE tenant_id=current_tenant() AND request_id=id FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF q.claimed_at IS NOT NULL THEN RETURN jsonb_build_object('fresh',false); END IF;
 PERFORM set_config('steerarco.principal_id',q.actor_id::text,true);
 payload_:=evaluation_fixture_validate(q.action,q.payload);
 UPDATE evaluation_fixture_requests SET claimed_at=clock_timestamp() WHERE tenant_id=q.tenant_id AND request_id=id;
 RETURN jsonb_build_object('fresh',true,'action',q.action,'payload',payload_);
END$$;

ALTER FUNCTION evaluation_job(uuid) RENAME TO evaluation_job_pre_replacement;
REVOKE ALL ON FUNCTION evaluation_job_pre_replacement(uuid) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION evaluation_job(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 RETURN evaluation_job_pre_replacement(id)||jsonb_build_object('replaces_bundle',
  (SELECT old_bundle_id FROM evaluation_replacements WHERE tenant_id=current_tenant() AND root_id=id));
END$$;

CREATE FUNCTION evaluation_reprepare_job(key_ text,id uuid,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE old_job jsonb; new_job jsonb; snap jsonb; b execution_bundles; m memberships; h text; prior command_dedup;
 old_identity jsonb; new_identity jsonb; c jsonb;BEGIN
 PERFORM require_authority(); m:=gate(true); old_job:=evaluation_job(id);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['expected_view_revision','job'] OR (p-ARRAY['expected_view_revision','job'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-reprepare',jsonb_build_object('root_id',id,'payload',p));
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'eval-reprepare'||key_,0));
 SELECT * INTO prior FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.reprepare' AND command_key=key_;
 IF FOUND THEN IF prior.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN evaluation_job((prior.response_reference->>'root_id')::uuid); END IF;
 snap:=evaluation_job_snapshot((old_job->>'bundle_id')::uuid);
 IF snap->'projection'->>'view_revision' IS DISTINCT FROM p->>'expected_view_revision' THEN PERFORM fail('VIEW_CHANGED'); END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=(old_job->>'bundle_id')::uuid;
 IF evaluation_action_reason(b,snap,m,'authorize_reprepare')<>'ALLOWED' THEN PERFORM fail('CONSUMED_INTENT_CANNOT_REPREPARE'); END IF;
 c:=evaluation_case(p->'job'->>'case_id'); old_identity:=payment_identity(current_tenant(),old_job->'context'); new_identity:=payment_identity(current_tenant(),c->'context');
 IF (old_identity-ARRAY['account_revision','charge_revision']) IS DISTINCT FROM (new_identity-ARRAY['account_revision','charge_revision']) THEN PERFORM fail('CANONICAL_IDENTITY_IMMUTABLE'); END IF;
 new_job:=evaluation_create_job('replacement:'||h,p->'job');
 PERFORM bundle_command('authorize_reprepare',key_,jsonb_build_object('old_bundle_id',b.bundle_id,'root_id',new_job->>'root_id','scope_id',new_job->>'scope_id'));
 INSERT INTO evaluation_replacements VALUES(current_tenant(),(new_job->>'root_id')::uuid,b.bundle_id);
 PERFORM authority_audit('evaluation.reprepare',key_,p);
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.reprepare',key_,h,new_job);
 RETURN evaluation_job((new_job->>'root_id')::uuid);
END$$;

CREATE FUNCTION evaluation_finance_digest() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT encode(sha256(convert_to(jsonb_build_object(
  'limits',(SELECT jsonb_agg(to_jsonb(l) ORDER BY dimension_key,currency) FROM financial_limits l WHERE tenant_id=current_tenant()),
  'windows',(SELECT jsonb_agg(to_jsonb(w) ORDER BY dimension_key,currency,window_id) FROM financial_windows w WHERE tenant_id=current_tenant()))::text,'UTF8')),'hex')
$$;
ALTER FUNCTION evaluation_index(text) RENAME TO evaluation_index_pre_operator;
REVOKE ALL ON FUNCTION evaluation_index_pre_operator(text) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION evaluation_index(kind_ text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE result jsonb;BEGIN
 result:=evaluation_index_pre_operator(kind_);
 IF kind_='admin' THEN RETURN result||jsonb_build_object('configuration_digest',evaluation_finance_digest(),'policy_epoch',(SELECT policy_epoch::text FROM tenants WHERE tenant_id=current_tenant())); END IF;
 RETURN result;
END$$;
CREATE FUNCTION evaluation_configure_finance(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships; h text; prior command_dedup;BEGIN
 PERFORM require_authority();
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['expected_configuration_digest','limits'] OR (p-ARRAY['expected_configuration_digest','limits'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('evaluation-finance',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||current_principal()::text||'eval-finance'||key_,0));
 PERFORM 1 FROM tenants WHERE tenant_id=current_tenant() FOR UPDATE;
 m:=gate(true); IF m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 PERFORM financial_lock(current_tenant());
 SELECT * INTO prior FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route='evaluation.finance' AND command_key=key_;
 IF FOUND THEN IF prior.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN evaluation_index('admin'); END IF;
 IF evaluation_finance_digest() IS DISTINCT FROM p->>'expected_configuration_digest' THEN PERFORM fail('EXPOSURE_CHANGED'); END IF;
 PERFORM financial_configure(jsonb_build_object('limits',p->'limits'));
 PERFORM authority_audit('evaluation.finance',key_,p);
 INSERT INTO command_dedup VALUES(current_tenant(),current_principal(),'evaluation.finance',key_,h,'{}');
 RETURN evaluation_index('admin');
END$$;

REVOKE ALL ON FUNCTION evaluation_fixture_validate(text,jsonb),evaluation_fixture_request(text,text,jsonb),evaluation_fixture_claim(uuid),evaluation_job(uuid),evaluation_reprepare_job(text,uuid,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION evaluation_finance_digest(),evaluation_index(text),evaluation_configure_finance(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION evaluation_fixture_request(text,text,jsonb),evaluation_reprepare_job(text,uuid,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION evaluation_fixture_claim(uuid) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_job(uuid) TO steerarco_api,steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_index(text) TO steerarco_api,steerarco_broker;
GRANT EXECUTE ON FUNCTION evaluation_configure_finance(text,jsonb) TO steerarco_authority;
INSERT INTO schema_migrations VALUES('036_operator_recovery',now());
COMMIT;
