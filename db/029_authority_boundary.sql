-- C4: independently authenticated human authority has a distinct database role.
BEGIN;
SET search_path=steerarco,pg_catalog;
DO $$BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_authority') THEN CREATE ROLE steerarco_authority NOLOGIN; END IF;
END$$;
-- Inheritance is one-way: authority may use existing read/narrowing procedures;
-- API/broker logins cannot become or SET ROLE to authority.
GRANT steerarco_api TO steerarco_authority;
CREATE TABLE authority_events (
 tenant_id uuid NOT NULL REFERENCES tenants, event_id uuid NOT NULL DEFAULT gen_random_uuid(),
 actor_id uuid NOT NULL, action text NOT NULL, command_key text NOT NULL,
 request_digest digest256 NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,event_id));
CREATE TABLE workflow_role_grants (
 tenant_id uuid NOT NULL REFERENCES tenants, principal_id uuid NOT NULL,
 capability text NOT NULL CHECK(capability IN('author','publisher','job_approver')),
 granted_by uuid NOT NULL, revision bigint NOT NULL DEFAULT 1, revoked_at timestamptz,
 PRIMARY KEY(tenant_id,principal_id,capability));
CREATE TABLE bundle_approval_roles (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, role_revision bigint NOT NULL,
 PRIMARY KEY(tenant_id,bundle_id), FOREIGN KEY(tenant_id,bundle_id) REFERENCES bundle_approvals);
ALTER TABLE bundle_approval_roles ENABLE ROW LEVEL SECURITY;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON bundle_approval_roles FOR EACH ROW EXECUTE FUNCTION immutable_row();
REVOKE ALL ON bundle_approval_roles FROM PUBLIC;
ALTER TABLE authority_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_role_grants ENABLE ROW LEVEL SECURITY;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON authority_events FOR EACH ROW EXECUTE FUNCTION immutable_row();
REVOKE ALL ON authority_events,workflow_role_grants FROM PUBLIC;

CREATE FUNCTION require_authority() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF NOT pg_has_role(session_user,'steerarco_authority','member') THEN PERFORM fail('AUTHORITY_SERVICE_REQUIRED'); END IF;
 -- No early SHARE lock: existing policy commands take tenant UPDATE before
 -- gate(), and a wrapper must not invert that order.
 IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal()
  AND principal_kind='HUMAN' AND role IN('owner','admin','reviewer') AND revoked_at IS NULL) THEN PERFORM fail('POLICY_DENIED'); END IF;
END$$;

-- Revoking then re-granting a role cannot resurrect an old job approval.
CREATE FUNCTION capture_approval_role() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE g workflow_role_grants;BEGIN
 SELECT * INTO g FROM workflow_role_grants WHERE tenant_id=NEW.tenant_id AND principal_id=NEW.actor_id
  AND capability='job_approver' AND revoked_at IS NULL FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('JOB_APPROVER_REQUIRED'); END IF;
 INSERT INTO bundle_approval_roles VALUES(NEW.tenant_id,NEW.bundle_id,g.revision);
 RETURN NEW;
END$$;
CREATE TRIGGER approval_role AFTER INSERT ON bundle_approvals FOR EACH ROW EXECUTE FUNCTION capture_approval_role();
ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_authority;
REVOKE ALL ON FUNCTION bundle_gate_pre_authority(execution_bundles,boolean) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker;
CREATE FUNCTION bundle_gate(b execution_bundles,approved boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM bundle_gate_pre_authority(b,approved);
 IF approved THEN
  PERFORM 1 FROM bundle_approvals a JOIN bundle_approval_roles r USING(tenant_id,bundle_id)
   JOIN workflow_role_grants g ON g.tenant_id=a.tenant_id AND g.principal_id=a.actor_id
   WHERE a.tenant_id=b.tenant_id AND a.bundle_id=b.bundle_id AND g.capability='job_approver'
    AND g.revoked_at IS NULL AND g.revision=r.role_revision FOR SHARE OF g;
  IF NOT FOUND THEN PERFORM fail('JOB_APPROVER_REQUIRED'); END IF;
 END IF;
END$$;
REVOKE ALL ON FUNCTION capture_approval_role(),bundle_gate(execution_bundles,boolean) FROM PUBLIC;
CREATE FUNCTION authority_audit(action_ text,key_ text,p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 INSERT INTO authority_events(tenant_id,actor_id,action,command_key,request_digest)
  VALUES(current_tenant(),current_principal(),action_,key_,kernel_semantic_digest('authority-command',p));
END$$;

-- Guard every existing multiplexed widening entry, retaining the reviewed
-- original algorithm and allowing narrowing/ordinary execution on API roles.
DO $$DECLARE item record; previous_ text;BEGIN
 FOR item IN SELECT * FROM (VALUES
  ('kernel_command',ARRAY['confirm','delegate','approve','resume','replay']),
  ('connected_execution_command',ARRAY['approve']),
  ('bundle_command',ARRAY['approve','quarantine_ack','authorize_reprepare','close_unknown']),
  ('scope_rules_command',ARRAY['publish','template']),
  ('package_registry_command',ARRAY['install','enable']),
  ('agent_enrollment_command',ARRAY['create','reconnect','approve']),
  ('agent_document_command',ARRAY['approve']),
  ('recovery_command',ARRAY['renew']),
  ('service_connection_command',ARRAY['create','reconnect','restrict','refresh_start','refresh'])
 ) AS commands(name,routes) LOOP
  previous_:=item.name||'_pre_authority';
  EXECUTE format('ALTER FUNCTION %I(text,text,jsonb) RENAME TO %I',item.name,previous_);
  EXECUTE format('REVOKE ALL ON FUNCTION %I(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_authority,steerarco_broker,steerarco_worker,steerarco_recovery,steerarco_writer,steerarco_janitor',previous_);
  EXECUTE format($fn$
   CREATE FUNCTION %I(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=steerarco,pg_catalog,pg_temp AS $body$
   DECLARE result jsonb; widening boolean:=route_=ANY(%L::text[]);BEGIN
    IF widening THEN PERFORM require_authority(); END IF;
    IF %L='bundle_command' AND route_='approve' AND NOT EXISTS(SELECT FROM workflow_role_grants WHERE tenant_id=current_tenant()
      AND principal_id=current_principal() AND capability='job_approver' AND revoked_at IS NULL) THEN PERFORM fail('JOB_APPROVER_REQUIRED'); END IF;
    result:=%I(route_,key_,p);
    IF widening THEN PERFORM authority_audit(%L||'.'||route_,key_,p); END IF;
    RETURN result;
   END$body$;
  $fn$,item.name,item.routes,item.name,previous_,item.name);
  EXECUTE format('REVOKE ALL ON FUNCTION %I(text,text,jsonb) FROM PUBLIC',item.name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION %I(text,text,jsonb) TO steerarco_api,steerarco_authority',item.name);
 END LOOP;
END$$;
GRANT EXECUTE ON FUNCTION kernel_command(text,text,jsonb) TO steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
GRANT EXECUTE ON FUNCTION connected_execution_command(text,text,jsonb),bundle_command(text,text,jsonb) TO steerarco_broker;
GRANT EXECUTE ON FUNCTION recovery_command(text,text,jsonb) TO steerarco_recovery;

-- Outstanding old pairing receipts cannot restore membership after this boundary
-- is installed. Already redeemed identities retain their historical meaning.
UPDATE agent_enrollments SET expires_at=least(expires_at,clock_timestamp()) WHERE state<>'REDEEMED';

-- Dedicated widening functions have no API EXECUTE grant at all.
REVOKE ALL ON FUNCTION financial_configure(jsonb),evaluation_runtime_configure(text,text) FROM PUBLIC,steerarco_api;
GRANT EXECUTE ON FUNCTION financial_configure(jsonb),evaluation_runtime_configure(text,text) TO steerarco_authority;
REVOKE ALL ON FUNCTION service_connection_secret(uuid,bigint,uuid) FROM steerarco_api;
GRANT EXECUTE ON FUNCTION service_connection_secret(uuid,bigint,uuid) TO steerarco_authority;

-- Defense in depth on durable approvals. Calls through an overlooked renamed
-- procedure still cannot turn API-supplied HUMAN claims into approval.
CREATE FUNCTION guard_human_approval() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM require_authority(); RETURN NEW;
END$$;
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['confirmations','approvals','bundle_approvals','agent_execution_approvals'] LOOP
  EXECUTE format('CREATE TRIGGER human_authority BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION guard_human_approval()',n);
 END LOOP;
END$$;

CREATE FUNCTION authority_control(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; h text; old command_dedup; result jsonb; member memberships; id uuid; q bigint; required text[];BEGIN
 PERFORM require_authority();
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p) IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('authority-control',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'authority.'||route_||key_,0));
 PERFORM 1 FROM tenants WHERE tenant_id=t FOR UPDATE;
 m:=gate(true);
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='authority.'||route_ AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN old.response_reference; END IF;
 IF m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 required:=CASE route_
  WHEN 'workflow_role' THEN ARRAY['principal_id','capability']
  WHEN 'membership' THEN ARRAY['principal_id','kind','role','entitlement','expected_revision']
  WHEN 'tenant_quota' THEN ARRAY['dimension','approved','expected_approved']
  WHEN 'tenant_stop_release' THEN ARRAY['expected_policy_epoch']
  WHEN 'account_stop_release' THEN ARRAY['account','environment','expected_revision'] END;
 IF required IS NULL OR NOT p ?& required OR (p - required)<>'{}'::jsonb THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 IF route_='workflow_role' THEN
  id:=(p->>'principal_id')::uuid;
  IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=id AND principal_kind='HUMAN' AND revoked_at IS NULL) THEN PERFORM fail('NOT_FOUND'); END IF;
  INSERT INTO workflow_role_grants VALUES(t,id,p->>'capability',current_principal(),1,NULL)
   ON CONFLICT(tenant_id,principal_id,capability) DO UPDATE SET revoked_at=NULL,revision=workflow_role_grants.revision+1,granted_by=current_principal();
  result:=jsonb_build_object('principal_id',id,'capability',p->>'capability');
 ELSIF route_='membership' THEN
  id:=(p->>'principal_id')::uuid;
  IF (p->>'kind'='HUMAN' AND p->>'role' IN('owner','admin','reviewer','viewer')) IS NOT TRUE
   AND (p->>'kind'='AGENT' AND p->>'role'='agent') IS NOT TRUE THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  IF jsonb_typeof(p->'entitlement') IS DISTINCT FROM 'object' OR EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=id AND principal_kind<>p->>'kind') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  SELECT * INTO member FROM memberships WHERE tenant_id=t AND principal_id=id AND role=p->>'role';
  IF quantity(p->>'expected_revision')<>coalesce(member.revision,0) THEN PERFORM fail('VERSION_CHANGED'); END IF;
  INSERT INTO memberships VALUES(t,id,p->>'kind',p->>'role',p->'entitlement',1,NULL)
   ON CONFLICT(tenant_id,principal_id,role) DO UPDATE SET entitlement=EXCLUDED.entitlement,revoked_at=NULL,revision=memberships.revision+1;
  result:=jsonb_build_object('principal_id',id,'role',p->>'role');
 ELSIF route_='tenant_quota' THEN
  q:=quantity(p->>'approved');
  IF p->>'dimension' NOT IN('read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  IF quantity(p->>'expected_approved')<>coalesce((SELECT approved FROM tenant_quotas WHERE tenant_id=t AND dimension=p->>'dimension'),0) THEN PERFORM fail('VERSION_CHANGED'); END IF;
  INSERT INTO tenant_quotas(tenant_id,dimension,approved) VALUES(t,p->>'dimension',q)
   ON CONFLICT(tenant_id,dimension) DO UPDATE SET approved=EXCLUDED.approved;
  result:=jsonb_build_object('dimension',p->>'dimension','approved',q::text);
 ELSIF route_='tenant_stop_release' THEN
  IF quantity(p->>'expected_policy_epoch')<>(SELECT policy_epoch FROM tenants WHERE tenant_id=t) THEN PERFORM fail('VERSION_CHANGED'); END IF;
  UPDATE tenants SET stopped=false WHERE tenant_id=t;
  result:=jsonb_build_object('tenant_id',t,'stopped',false);
 ELSIF route_='account_stop_release' THEN
  PERFORM financial_lock(t);
  UPDATE payment_account_state SET stopped=false,revision=revision+1 WHERE tenant_id=t AND canonical_account=p->>'account' AND environment=p->>'environment' AND revision=quantity(p->>'expected_revision');
  IF NOT FOUND THEN PERFORM fail('VERSION_CHANGED'); END IF;
  result:=jsonb_build_object('account',p->>'account','stopped',false);
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 PERFORM authority_audit('authority.'||route_,key_,p);
 INSERT INTO command_dedup VALUES(t,current_principal(),'authority.'||route_,key_,h,result);
 RETURN result;
END$$;

CREATE FUNCTION operator_narrow(route_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships; t uuid:=current_tenant();BEGIN
 IF route_ IN('tenant_stop','workflow_role_revoke') THEN PERFORM 1 FROM tenants WHERE tenant_id=t FOR UPDATE; END IF;
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF route_='tenant_stop' THEN UPDATE tenants SET stopped=true WHERE tenant_id=t;
 ELSIF route_='workflow_role_revoke' THEN
  UPDATE workflow_role_grants SET revoked_at=clock_timestamp(),revision=revision+1
   WHERE tenant_id=t AND principal_id=(p->>'principal_id')::uuid AND capability=p->>'capability';
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 ELSIF route_='account_stop' THEN
  PERFORM financial_lock(t);
  UPDATE payment_account_state SET stopped=true,revision=revision+1 WHERE tenant_id=t AND canonical_account=p->>'account' AND environment=p->>'environment';
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO authority_events(tenant_id,actor_id,action,command_key,request_digest)
  VALUES(t,current_principal(),route_,'narrow-'||gen_random_uuid()::text,kernel_semantic_digest('narrowing',p));
 RETURN jsonb_build_object('stopped',true);
END$$;

REVOKE ALL ON FUNCTION require_authority(),authority_audit(text,text,jsonb),guard_human_approval(),authority_control(text,text,jsonb),operator_narrow(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION require_authority() TO steerarco_api,steerarco_authority;
GRANT EXECUTE ON FUNCTION authority_control(text,text,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION operator_narrow(text,jsonb) TO steerarco_api,steerarco_authority;
INSERT INTO schema_migrations VALUES('029_authority_boundary',now());
COMMIT;
