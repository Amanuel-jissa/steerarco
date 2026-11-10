-- C2: reference obligations and trusted case are independent of the candidate.
BEGIN;
SET search_path=steerarco,pg_catalog;

CREATE TABLE reviewed_obligation_templates (
 template_id text PRIMARY KEY, body jsonb NOT NULL, digest digest256 NOT NULL UNIQUE);
INSERT INTO reviewed_obligation_templates
 SELECT body->>'template_id',body,kernel_semantic_digest('template-obligations',body) FROM (VALUES
 ('{"schema_version":"steerarco.template_obligations/1","template_id":"refund_only-v1","required_effect_roles":["refund"],"terminal_predicates":["refund.issued"]}'::jsonb),
 ('{"schema_version":"steerarco.template_obligations/1","template_id":"refund_then_notice-v1","required_effect_roles":["refund","notice"],"terminal_predicates":["refund.issued","notice.accepted"]}'::jsonb)
 ) data(body);
CREATE TABLE trusted_cases (
 tenant_id uuid NOT NULL REFERENCES tenants, case_id text NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 body jsonb NOT NULL, digest digest256 NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,case_id,revision));
CREATE TABLE trusted_case_heads (
 tenant_id uuid NOT NULL, case_id text NOT NULL, revision bigint NOT NULL, valid_until timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,case_id), FOREIGN KEY(tenant_id,case_id,revision) REFERENCES trusted_cases);
CREATE TABLE job_intent_confirmations (
 tenant_id uuid NOT NULL, root_id uuid NOT NULL, contract_revision bigint NOT NULL,
 case_id text NOT NULL, case_revision bigint NOT NULL, case_digest digest256 NOT NULL,
 template_id text NOT NULL REFERENCES reviewed_obligation_templates, template_digest digest256 NOT NULL,
 actor_id uuid NOT NULL, actor_revision bigint NOT NULL, confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,root_id), FOREIGN KEY(tenant_id,root_id) REFERENCES roots,
 FOREIGN KEY(tenant_id,case_id,case_revision) REFERENCES trusted_cases);
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['reviewed_obligation_templates','trusted_cases','job_intent_confirmations'] LOOP
  EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['reviewed_obligation_templates','trusted_cases','trusted_case_heads','job_intent_confirmations'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;

CREATE FUNCTION trusted_case_record(p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); body_ jsonb:=p->'body'; c jsonb:=body_->'context'; h text; current_ trusted_case_heads; old trusted_cases; rev bigint; expiry timestamptz;BEGIN
 PERFORM bundle_broker();
 IF p->>'qualification' IS DISTINCT FROM 'SIMULATOR' OR body_->>'schema_version' IS DISTINCT FROM 'steerarco.trusted_case/1'
  OR jsonb_typeof(c) IS DISTINCT FROM 'object' OR NOT EXISTS(SELECT FROM reviewed_obligation_templates WHERE template_id=body_->>'template_id')
  OR (body_-ARRAY['schema_version','context','template_id'])<>'{}' OR (p-ARRAY['body','qualification','valid_until'])<>'{}'
  OR coalesce(length(c->>'case_id'),0) NOT BETWEEN 1 AND 256 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 rev:=quantity(c->>'eligibility_revision'); expiry:=(p->>'valid_until')::timestamptz;
 IF rev<1 OR expiry IS NULL OR expiry<=clock_timestamp() OR expiry>clock_timestamp()+interval '15 minutes' THEN PERFORM fail('STALE_CASE_EVIDENCE'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'case:'||(c->>'case_id'),0));
 SELECT * INTO current_ FROM trusted_case_heads WHERE tenant_id=t AND case_id=c->>'case_id' FOR UPDATE;
 IF FOUND AND current_.revision>rev THEN PERFORM fail('STALE_CASE_EVIDENCE'); END IF;
 h:=kernel_semantic_digest('trusted-case',body_);
 SELECT * INTO old FROM trusted_cases WHERE tenant_id=t AND case_id=c->>'case_id' AND revision=rev;
 IF FOUND THEN IF old.digest<>h THEN PERFORM fail('CASE_EVIDENCE_CONFLICT'); END IF;
 ELSE INSERT INTO trusted_cases(tenant_id,case_id,revision,body,digest) VALUES(t,c->>'case_id',rev,body_,h); END IF;
 INSERT INTO trusted_case_heads VALUES(t,c->>'case_id',rev,expiry)
  ON CONFLICT(tenant_id,case_id) DO UPDATE SET revision=EXCLUDED.revision,valid_until=EXCLUDED.valid_until;
 RETURN jsonb_build_object('case_id',c->>'case_id','revision',rev::text,'digest',h);
END$$;

CREATE FUNCTION intent_confirm(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; r roots; c trusted_cases; head trusted_case_heads; ref reviewed_obligation_templates;
 h text; old command_dedup; result jsonb; context_ jsonb; prior job_intent_confirmations;BEGIN
 PERFORM require_authority(); m:=gate(true);
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['root_id','expected_revision','case_digest','template_digest']
  OR (p-ARRAY['root_id','expected_revision','case_digest','template_digest'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('intent-confirm',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'intent-confirm'||key_,0));
 SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=(p->>'root_id')::uuid FOR UPDATE;
 IF NOT FOUND OR r.owner_id<>current_principal() OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF quantity(p->>'expected_revision')<>r.current_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='intent-confirm' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN old.response_reference; END IF;
 IF r.lifecycle<>'CONFIRMED' OR EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r.root_id) THEN PERFORM fail('INTENT_CONFIRMATION_TOO_LATE'); END IF;
 SELECT body->'evaluation'->'binding' INTO context_ FROM contract_revisions WHERE tenant_id=t AND root_id=r.root_id AND revision=r.current_revision;
 SELECT * INTO head FROM trusted_case_heads WHERE tenant_id=t AND case_id=context_->>'case_id' FOR SHARE;
 IF NOT FOUND OR head.valid_until<=clock_timestamp() OR head.revision<>quantity(context_->>'eligibility_revision') THEN PERFORM fail('STALE_CASE_EVIDENCE'); END IF;
 SELECT * INTO c FROM trusted_cases WHERE tenant_id=t AND case_id=head.case_id AND revision=head.revision;
 SELECT * INTO ref FROM reviewed_obligation_templates WHERE template_id=c.body->>'template_id';
 IF c.body->'context' IS DISTINCT FROM context_ OR c.digest IS DISTINCT FROM p->>'case_digest' OR ref.digest IS DISTINCT FROM p->>'template_digest' THEN PERFORM fail('CONFIRMED_INTENT_MISMATCH'); END IF;
 SELECT * INTO prior FROM job_intent_confirmations WHERE tenant_id=t AND root_id=r.root_id;
 IF FOUND THEN
  IF prior.contract_revision<>r.current_revision OR prior.case_digest<>c.digest OR prior.template_digest<>ref.digest OR prior.actor_revision<>m.revision THEN PERFORM fail('INTENT_ALREADY_CONFIRMED'); END IF;
  result:=to_jsonb(prior);
 ELSE
  INSERT INTO job_intent_confirmations(tenant_id,root_id,contract_revision,case_id,case_revision,case_digest,template_id,template_digest,actor_id,actor_revision)
   VALUES(t,r.root_id,r.current_revision,c.case_id,c.revision,c.digest,ref.template_id,ref.digest,current_principal(),m.revision) RETURNING to_jsonb(job_intent_confirmations.*) INTO result;
 END IF;
 PERFORM authority_audit('intent.confirm',key_,p);
 INSERT INTO command_dedup VALUES(t,current_principal(),'intent-confirm',key_,h,result);
 RETURN result;
END$$;

CREATE FUNCTION intent_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE i job_intent_confirmations;BEGIN
 PERFORM gate();
 IF NOT can_read_root(id) THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT * INTO i FROM job_intent_confirmations WHERE tenant_id=current_tenant() AND root_id=id;
 IF NOT FOUND THEN PERFORM fail('INTENT_CONFIRMATION_REQUIRED'); END IF;
 RETURN jsonb_build_object('confirmation',to_jsonb(i),
  'current_case',(SELECT to_jsonb(h) FROM trusted_case_heads h WHERE tenant_id=i.tenant_id AND case_id=i.case_id),
  'case',(SELECT to_jsonb(c) FROM trusted_cases c WHERE tenant_id=i.tenant_id AND case_id=i.case_id AND revision=i.case_revision),
  'template',(SELECT to_jsonb(r) FROM reviewed_obligation_templates r WHERE template_id=i.template_id));
END$$;

CREATE FUNCTION check_bundle_intent(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE i job_intent_confirmations; c trusted_cases; head trusted_case_heads; ref reviewed_obligation_templates; roles_ jsonb; terminal_ jsonb;BEGIN
 SELECT * INTO i FROM job_intent_confirmations WHERE tenant_id=b.tenant_id AND root_id=b.root_id;
 IF NOT FOUND THEN PERFORM fail('INTENT_CONFIRMATION_REQUIRED'); END IF;
 SELECT * INTO head FROM trusted_case_heads WHERE tenant_id=b.tenant_id AND case_id=i.case_id FOR SHARE;
 IF NOT FOUND OR head.revision<>i.case_revision OR head.valid_until<=clock_timestamp() THEN PERFORM fail('STALE_CASE_EVIDENCE'); END IF;
 SELECT * INTO c FROM trusted_cases WHERE tenant_id=b.tenant_id AND case_id=i.case_id AND revision=i.case_revision;
 SELECT * INTO ref FROM reviewed_obligation_templates WHERE template_id=i.template_id;
 IF i.contract_revision<>b.contract_revision OR i.case_digest<>c.digest OR i.template_digest<>ref.digest
  OR c.body->'context' IS DISTINCT FROM b.body->'context'
  OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=b.tenant_id AND principal_id=i.actor_id AND principal_kind='HUMAN' AND revoked_at IS NULL AND revision=i.actor_revision)
  THEN PERFORM fail('CONFIRMED_INTENT_MISMATCH'); END IF;
 SELECT jsonb_agg(value->'role' ORDER BY ord) INTO roles_ FROM jsonb_array_elements(b.body->'effects') WITH ORDINALITY x(value,ord);
 -- Built-in compiled contracts. Customer-published compiled versions extend this
 -- lookup in the compiler checkpoint; arbitrary candidate claims are never used.
 terminal_:=CASE b.body->>'workflow' WHEN 'refund_only' THEN '["refund.issued"]'::jsonb
  WHEN 'refund_then_notice' THEN '["refund.issued","notice.accepted"]'::jsonb ELSE '[]'::jsonb END;
 IF roles_ IS DISTINCT FROM ref.body->'required_effect_roles' OR NOT terminal_ @> (ref.body->'terminal_predicates') THEN PERFORM fail('INTENT_OBLIGATIONS_MISMATCH'); END IF;
END$$;
CREATE FUNCTION enforce_bundle_intent() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN PERFORM check_bundle_intent(NEW); RETURN NEW; END$$;
CREATE TRIGGER intent_conformance BEFORE INSERT ON execution_bundles FOR EACH ROW EXECUTE FUNCTION enforce_bundle_intent();
ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_intent;
REVOKE ALL ON FUNCTION bundle_gate_pre_intent(execution_bundles,boolean) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_gate(b execution_bundles,approved boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM bundle_gate_pre_intent(b,approved);
 PERFORM check_bundle_intent(b);
END$$;
REVOKE ALL ON FUNCTION trusted_case_record(jsonb),intent_confirm(text,jsonb),intent_snapshot(uuid),check_bundle_intent(execution_bundles),enforce_bundle_intent(),bundle_gate(execution_bundles,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION trusted_case_record(jsonb) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION intent_confirm(text,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION intent_snapshot(uuid) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('030_intent_obligations',now());
COMMIT;
