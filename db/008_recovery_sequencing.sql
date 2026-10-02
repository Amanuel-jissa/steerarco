-- Root effect serialization also governs controlled forward document writes.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE OR REPLACE FUNCTION recovery_authority(t uuid,r uuid,s uuid,doc uuid,action text,is_restore boolean DEFAULT false) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE c jsonb;m memberships;sc jsonb;BEGIN
 m:=gate(true);
 -- The caller holds the root mutex before this gate. Recovery consumes an
 -- existing protected hold; a new forward write cannot bypass uncertain mail.
 IF NOT is_restore AND EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r AND state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
 IF EXISTS(SELECT FROM tenants WHERE tenant_id=t AND stopped) OR NOT EXISTS(SELECT FROM policy_versions p JOIN tenants q ON(q.tenant_id=p.tenant_id AND q.policy_epoch=p.epoch) WHERE p.tenant_id=t AND p.body->>'docs'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
 SELECT scope_body INTO sc FROM scopes WHERE tenant_id=t AND scope_id=s AND root_id=r;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r)) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF NOT coalesce(sc->'document_ids' ? doc::text,false) OR NOT EXISTS(SELECT FROM jsonb_array_elements(sc->'allowed_actions') a WHERE a->>'name'=action) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF NOT is_restore AND (EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=r AND (deadline<=clock_timestamp() OR lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW'))) OR EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id IN(SELECT scope_id FROM ancestor_ids(t,s)) AND revoked_at IS NOT NULL)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM documents WHERE tenant_id=t AND document_id=doc AND NOT coalesce(sc->'client_ids' ? client_id::text,false)) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF m.role NOT IN('owner','admin','reviewer') OR coalesce(m.entitlement->>'docs','false')<>'true' OR NOT coalesce(m.entitlement->'client_ids' ? (SELECT client_id::text FROM documents WHERE tenant_id=t AND document_id=doc),true) THEN PERFORM fail('POLICY_DENIED'); END IF;
END $$;
INSERT INTO schema_migrations(version) VALUES('008_recovery_sequencing');
COMMIT;
