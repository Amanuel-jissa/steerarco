-- Supervised evaluation restore fence. Only a trusted DB administrator installs
-- it while all known old mutators are stopped. No application command clears it.
-- This is not an independent production journal or external incarnation fence.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE evaluation_restore_fences (
 tenant_id uuid PRIMARY KEY REFERENCES tenants, evidence_digest digest256 NOT NULL,
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 1024),
 installed_at timestamptz NOT NULL DEFAULT clock_timestamp());
ALTER TABLE evaluation_restore_fences ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON evaluation_restore_fences FROM PUBLIC;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON evaluation_restore_fences FOR EACH ROW EXECUTE FUNCTION immutable_row();

-- Preserve the function identity so even previously parsed callers use the
-- fence. Restored tenants remain offline for administrator investigation. No
-- runtime identity may turn incomplete restored history into new authority.
CREATE OR REPLACE FUNCTION gate(human boolean DEFAULT false) RETURNS memberships LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships;BEGIN
 PERFORM 1 FROM tenants WHERE tenant_id=current_tenant() FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM 1 FROM memberships WHERE tenant_id=current_tenant() ORDER BY principal_id,role FOR SHARE;
 SELECT * INTO m FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND revoked_at IS NULL ORDER BY role LIMIT 1 FOR SHARE;
 IF NOT FOUND OR m.role NOT IN('owner','admin','reviewer','agent','service','viewer')
  OR (human AND (m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer'))) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM evaluation_restore_fences WHERE tenant_id=current_tenant()) THEN PERFORM fail('RESTORE_FENCED'); END IF;
 RETURN m;
END$$;
ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_restore;
REVOKE ALL ON FUNCTION bundle_gate_pre_restore(execution_bundles,boolean) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_gate(b execution_bundles,approved boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF EXISTS(SELECT FROM evaluation_restore_fences WHERE tenant_id=b.tenant_id) THEN PERFORM fail('RESTORE_FENCED'); END IF;
 PERFORM bundle_gate_pre_restore(b,approved);
END$$;
REVOKE ALL ON FUNCTION bundle_gate(execution_bundles,boolean) FROM PUBLIC;

ALTER FUNCTION evaluation_action_reason(execution_bundles,jsonb,memberships,text) RENAME TO evaluation_action_reason_pre_restore;
REVOKE ALL ON FUNCTION evaluation_action_reason_pre_restore(execution_bundles,jsonb,memberships,text) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION evaluation_action_reason(b execution_bundles,snap jsonb,m memberships,action_ text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF action_ NOT IN('inspect_evidence','stop','stop_account','stop_tenant')
  AND EXISTS(SELECT FROM evaluation_restore_fences WHERE tenant_id=b.tenant_id) THEN RETURN 'RESTORE_FENCED'; END IF;
 RETURN evaluation_action_reason_pre_restore(b,snap,m,action_);
END$$;
REVOKE ALL ON FUNCTION evaluation_action_reason(execution_bundles,jsonb,memberships,text) FROM PUBLIC;
INSERT INTO schema_migrations VALUES('039_evaluation_restore_fence',now());
COMMIT;
