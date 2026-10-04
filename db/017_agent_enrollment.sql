-- Device pairing extends membership; it never creates a root, approval or budget.
BEGIN;
SET search_path=steerarco,pg_catalog,pg_temp;
CREATE TABLE connected_agents (
 tenant_id uuid NOT NULL REFERENCES tenants,agent_id uuid NOT NULL,name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
 agent_type text NOT NULL CHECK(agent_type IN('codex','claude','http')),owner_id uuid NOT NULL,
 status text NOT NULL CHECK(status IN('ACTIVE','SUSPENDED','REVOKED')),revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 token_hash digest256 UNIQUE,fixture_only boolean NOT NULL DEFAULT false,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),last_seen_at timestamptz,
 PRIMARY KEY(tenant_id,agent_id));
CREATE TABLE agent_enrollments (
 tenant_id uuid NOT NULL REFERENCES tenants,enrollment_id uuid NOT NULL,owner_id uuid NOT NULL,name text NOT NULL,
 agent_type text NOT NULL CHECK(agent_type IN('codex','claude','http')),server_url text NOT NULL,
 claim_hash digest256 NOT NULL UNIQUE,device_hash digest256,device_fingerprint digest256,fixture_only boolean NOT NULL DEFAULT false,
 reconnect_agent_id uuid,state text NOT NULL CHECK(state IN('WAITING_DEVICE','WAITING_APPROVAL','APPROVED','REDEEMED')),
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),expires_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 approved_by uuid,approved_at timestamptz,redeemed_at timestamptz,agent_id uuid,
 PRIMARY KEY(tenant_id,enrollment_id),FOREIGN KEY(tenant_id,reconnect_agent_id) REFERENCES connected_agents);
CREATE TABLE agent_enrollment_events (
 event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,tenant_id uuid NOT NULL,
 agent_id uuid,enrollment_id uuid,actor_id uuid,kind text NOT NULL,occurred_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON agent_enrollment_events FOR EACH ROW EXECUTE FUNCTION immutable_row();

CREATE FUNCTION agent_public_view(a connected_agents) RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('agent_id',a.agent_id,'name',a.name,'agent_type',a.agent_type,'owner_id',a.owner_id,
 'status',a.status,'revision',a.revision::text,'created_at',a.created_at,'last_seen_at',a.last_seen_at,
 'registration','REGISTERED','connection',CASE WHEN a.status<>'ACTIVE' THEN a.status WHEN a.last_seen_at IS NULL THEN 'UNSEEN' ELSE 'CONNECTED' END,
 'task_authorization','PER_ROOT_REQUIRED','isolation','EXTERNAL_BOUNDARY_UNVERIFIED')
$$;
CREATE FUNCTION enrollment_public_view(e agent_enrollments) RETURNS jsonb LANGUAGE sql STABLE SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('enrollment_id',e.enrollment_id,'name',e.name,'agent_type',e.agent_type,'server_url',e.server_url,
 'revision',e.revision::text,'state',CASE WHEN e.state<>'REDEEMED' AND e.expires_at<=clock_timestamp() THEN 'EXPIRED' ELSE e.state END,
 'expires_at',e.expires_at,'device_fingerprint',e.device_fingerprint,'agent_id',e.agent_id)
$$;

CREATE FUNCTION agent_enrollment_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;e agent_enrollments;a connected_agents;
 old command_dedup;hash_ text;result jsonb;id uuid;ttl bigint;
BEGIN
 -- Serialize membership-revoking owner mutations before gate() acquires its
 -- existing membership SHARE locks, avoiding competing lock upgrades.
 IF route_ IN('suspend','revoke','reconnect') THEN
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'enrolled-membership',0));
 END IF;
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED');END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' OR octet_length(p::text)>8192 THEN PERFORM fail('INVALID_SCHEMA');END IF;
 hash_:=kernel_semantic_digest('enrollment-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'enrollment.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='enrollment.'||route_ AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>hash_ THEN PERFORM fail('COMMAND_HASH_MISMATCH');END IF;RETURN old.response_reference;END IF;
 IF route_ IN('create','reconnect') THEN
  IF (SELECT count(*) FROM agent_enrollments WHERE tenant_id=t AND owner_id=actor AND state<>'REDEEMED' AND expires_at>clock_timestamp())>=16 THEN PERFORM fail('ENROLLMENT_LIMIT');END IF;
  IF route_='reconnect' THEN
   SELECT * INTO a FROM connected_agents WHERE tenant_id=t AND agent_id=(p->>'agent_id')::uuid FOR UPDATE;
   IF NOT FOUND OR (a.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('NOT_FOUND');END IF;
   IF a.status='REVOKED' THEN PERFORM fail('AGENT_REVOKED');END IF;
   IF a.revision<>quantity(p->>'expected_revision') THEN PERFORM fail('VERSION_CHANGED');END IF;
  END IF;
  ttl:=quantity(p->>'expires_in');
  IF ttl NOT BETWEEN 60 AND 600 OR length(p->>'name') NOT BETWEEN 1 AND 80 OR p->>'agent_type' NOT IN('codex','claude','http') OR p->>'claim_hash' !~ '^[0-9a-f]{64}$' THEN PERFORM fail('INVALID_SCHEMA');END IF;
  id:=gen_random_uuid();
  INSERT INTO agent_enrollments(tenant_id,enrollment_id,owner_id,name,agent_type,server_url,claim_hash,fixture_only,reconnect_agent_id,state,expires_at)
   VALUES(t,id,actor,CASE WHEN route_='reconnect' THEN a.name ELSE p->>'name' END,CASE WHEN route_='reconnect' THEN a.agent_type ELSE p->>'agent_type' END,p->>'server_url',p->>'claim_hash',(p->>'fixture_only')::boolean,CASE WHEN route_='reconnect' THEN a.agent_id END,'WAITING_DEVICE',clock_timestamp()+make_interval(secs=>ttl::integer)) RETURNING * INTO e;
  result:=enrollment_public_view(e);
 ELSIF route_='approve' THEN
  SELECT * INTO e FROM agent_enrollments WHERE tenant_id=t AND enrollment_id=(p->>'enrollment_id')::uuid FOR UPDATE;
  IF NOT FOUND OR (e.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('NOT_FOUND');END IF;
  IF e.expires_at<=clock_timestamp() THEN PERFORM fail('ENROLLMENT_EXPIRED');END IF;
  IF e.revision<>quantity(p->>'expected_revision') THEN PERFORM fail('VERSION_CHANGED');END IF;
  IF e.state<>'WAITING_APPROVAL' OR e.device_fingerprint IS DISTINCT FROM p->>'device_fingerprint' THEN PERFORM fail('PAIRING_MISMATCH');END IF;
  UPDATE agent_enrollments SET state='APPROVED',approved_by=actor,approved_at=clock_timestamp(),revision=revision+1 WHERE tenant_id=t AND enrollment_id=e.enrollment_id RETURNING * INTO e;
  result:=enrollment_public_view(e);
 ELSIF route_ IN('suspend','revoke') THEN
  SELECT * INTO a FROM connected_agents WHERE tenant_id=t AND agent_id=(p->>'agent_id')::uuid FOR UPDATE;
  IF NOT FOUND OR (a.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('NOT_FOUND');END IF;
  IF a.revision<>quantity(p->>'expected_revision') THEN PERFORM fail('VERSION_CHANGED');END IF;
  IF a.status='REVOKED' THEN PERFORM fail('AGENT_REVOKED');END IF;
  UPDATE connected_agents SET status=CASE WHEN route_='suspend' THEN 'SUSPENDED' ELSE 'REVOKED' END,token_hash=NULL,revision=revision+1 WHERE tenant_id=t AND agent_id=a.agent_id RETURNING * INTO a;
  UPDATE memberships SET revoked_at=clock_timestamp(),revision=revision+1 WHERE tenant_id=t AND principal_id=a.agent_id AND role='agent';
  result:=agent_public_view(a);
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
 INSERT INTO agent_enrollment_events(tenant_id,agent_id,enrollment_id,actor_id,kind) VALUES(t,a.agent_id,e.enrollment_id,actor,route_);
 INSERT INTO command_dedup(tenant_id,principal_id,route,command_key,request_digest,response_reference) VALUES(t,actor,'enrollment.'||route_,key_,hash_,result);
 RETURN result;
END$$;

-- Only the authenticated API database role can redeem. No request chooses a
-- tenant/principal or entitlement. Locks make claim redemption single-use.
CREATE FUNCTION agent_pairing_public(route_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE e agent_enrollments;a connected_agents;owner_ memberships;id uuid;
BEGIN
 IF NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED');END IF;
 IF jsonb_typeof(p)<>'object' OR octet_length(p::text)>4096 OR p->>'claim_hash' !~ '^[0-9a-f]{64}$' OR p->>'device_hash' !~ '^[0-9a-f]{64}$' THEN PERFORM fail('INVALID_SCHEMA');END IF;
 SELECT * INTO e FROM agent_enrollments WHERE claim_hash=p->>'claim_hash' FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('INVALID_ENROLLMENT');END IF;
 IF e.expires_at<=clock_timestamp() THEN PERFORM fail('ENROLLMENT_EXPIRED');END IF;
 IF e.state='REDEEMED' THEN PERFORM fail('ENROLLMENT_USED');END IF;
 IF route_='redeem' THEN PERFORM pg_advisory_xact_lock(hashtextextended(e.tenant_id::text||'enrolled-membership',0));END IF;
 SELECT * INTO owner_ FROM memberships WHERE tenant_id=e.tenant_id AND principal_id=e.owner_id AND principal_kind='HUMAN' AND role IN('owner','admin') AND revoked_at IS NULL ORDER BY role LIMIT 1 FOR SHARE;
 IF NOT FOUND OR EXISTS(SELECT FROM tenants WHERE tenant_id=e.tenant_id AND stopped) THEN PERFORM fail('POLICY_DENIED');END IF;
 IF e.expires_at<=clock_timestamp() THEN PERFORM fail('ENROLLMENT_EXPIRED');END IF;
 IF route_='device' THEN
  IF e.state='WAITING_DEVICE' THEN
   UPDATE agent_enrollments SET device_hash=p->>'device_hash',device_fingerprint=p->>'device_hash',state='WAITING_APPROVAL',revision=revision+1 WHERE tenant_id=e.tenant_id AND enrollment_id=e.enrollment_id RETURNING * INTO e;
  ELSIF e.device_hash IS DISTINCT FROM p->>'device_hash' THEN PERFORM fail('PAIRING_MISMATCH');END IF;
  RETURN enrollment_public_view(e);
 ELSIF route_='redeem' THEN
  IF e.device_hash IS DISTINCT FROM p->>'device_hash' OR e.state<>'APPROVED' THEN PERFORM fail('PAIRING_APPROVAL_REQUIRED');END IF;
  IF p->>'token_hash' !~ '^[0-9a-f]{64}$' THEN PERFORM fail('INVALID_SCHEMA');END IF;
  id:=coalesce(e.reconnect_agent_id,gen_random_uuid());
  IF e.reconnect_agent_id IS NULL THEN
   INSERT INTO connected_agents(tenant_id,agent_id,name,agent_type,owner_id,status,token_hash,fixture_only) VALUES(e.tenant_id,id,e.name,e.agent_type,e.owner_id,'ACTIVE',p->>'token_hash',e.fixture_only) RETURNING * INTO a;
   INSERT INTO memberships(tenant_id,principal_id,principal_kind,role,entitlement,revision) VALUES(e.tenant_id,id,'AGENT','agent','{"client_ids":[],"send":false,"docs":false}',1);
  ELSE
   SELECT * INTO a FROM connected_agents WHERE tenant_id=e.tenant_id AND agent_id=id FOR UPDATE;
   IF a.status='REVOKED' THEN PERFORM fail('AGENT_REVOKED');END IF;
   UPDATE connected_agents SET status='ACTIVE',token_hash=p->>'token_hash',revision=revision+1 WHERE tenant_id=e.tenant_id AND agent_id=id RETURNING * INTO a;
   UPDATE memberships SET revoked_at=NULL,revision=revision+1 WHERE tenant_id=e.tenant_id AND principal_id=id AND role='agent';
  END IF;
  UPDATE agent_enrollments SET state='REDEEMED',redeemed_at=clock_timestamp(),agent_id=id,revision=revision+1 WHERE tenant_id=e.tenant_id AND enrollment_id=e.enrollment_id AND expires_at>clock_timestamp();
  IF NOT FOUND THEN PERFORM fail('ENROLLMENT_EXPIRED');END IF;
  INSERT INTO agent_enrollment_events(tenant_id,agent_id,enrollment_id,actor_id,kind) VALUES(e.tenant_id,id,e.enrollment_id,e.approved_by,'redeemed');
  RETURN agent_public_view(a)||jsonb_build_object('tenant_id',e.tenant_id,'principal_id',id,'kind','AGENT');
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
END$$;

CREATE FUNCTION agent_token_identity(hash_ text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE a connected_agents;BEGIN
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR hash_ !~ '^[0-9a-f]{64}$' THEN PERFORM fail('UNAUTHENTICATED');END IF;
 SELECT * INTO a FROM connected_agents WHERE token_hash=hash_ AND status='ACTIVE' FOR UPDATE;
 IF NOT FOUND OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=a.tenant_id AND principal_id=a.agent_id AND principal_kind='AGENT' AND role='agent' AND revoked_at IS NULL) OR EXISTS(SELECT FROM tenants WHERE tenant_id=a.tenant_id AND stopped) THEN PERFORM fail('UNAUTHENTICATED');END IF;
 UPDATE connected_agents SET last_seen_at=clock_timestamp() WHERE tenant_id=a.tenant_id AND agent_id=a.agent_id;
 RETURN jsonb_build_object('tenant_id',a.tenant_id,'principal_id',a.agent_id,'name',a.name,'kind','AGENT','agent_type',a.agent_type,'fixture_only',a.fixture_only);
END$$;

CREATE FUNCTION agent_enrollment_read(kind_ text,id_ uuid DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;e agent_enrollments;result jsonb;BEGIN
 m:=gate(true);IF m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED');END IF;
 IF kind_='agents' THEN SELECT coalesce(jsonb_agg(agent_public_view(a) ORDER BY a.created_at),'[]') INTO result FROM connected_agents a WHERE a.tenant_id=current_tenant() AND (a.owner_id=current_principal() OR m.role='admin');RETURN jsonb_build_object('schema_version','steerarco.connected_agents/1','agents',result);
 ELSIF kind_='enrollment' THEN SELECT * INTO e FROM agent_enrollments WHERE tenant_id=current_tenant() AND enrollment_id=id_ AND (owner_id=current_principal() OR m.role='admin');IF NOT FOUND THEN PERFORM fail('NOT_FOUND');END IF;RETURN enrollment_public_view(e);
 ELSE PERFORM fail('NOT_FOUND');END IF;
END$$;

-- A registered identity gets client access only from an operator's EXISTING
-- typed per-root delegation. Root/scope/ancestor accounting remains unchanged.
CREATE FUNCTION enrolled_agent_delegation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE client_ text;send_ boolean;docs_ boolean;BEGIN
 IF NOT EXISTS(SELECT FROM connected_agents WHERE tenant_id=NEW.tenant_id AND agent_id=NEW.principal_id AND status='ACTIVE') THEN RETURN NEW;END IF;
 -- The legacy gate already holds SHARE locks. Never wait for a registration
 -- writer while holding those locks; fail this delegation transaction closed.
 IF NOT pg_try_advisory_xact_lock(hashtextextended(NEW.tenant_id::text||'enrolled-membership',0)) THEN PERFORM fail('AGENT_CONFIGURATION_BUSY');END IF;
 IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=NEW.tenant_id AND principal_id=current_principal() AND principal_kind='HUMAN' AND role IN('owner','admin') AND revoked_at IS NULL) THEN PERFORM fail('POLICY_DENIED');END IF;
 SELECT body->>'client_id' INTO client_ FROM contract_revisions c JOIN roots r USING(tenant_id,root_id) WHERE c.tenant_id=NEW.tenant_id AND c.root_id=NEW.root_id AND c.revision=r.current_revision;
 send_:=EXISTS(SELECT FROM jsonb_array_elements(coalesce(NEW.scope_body->'allowed_actions','[]')) action WHERE action->>'name'='mail.send');
 docs_:=EXISTS(SELECT FROM jsonb_array_elements(coalesce(NEW.scope_body->'allowed_actions','[]')) action WHERE action->>'name' LIKE 'docs.%');
 UPDATE memberships SET entitlement=jsonb_build_object('client_ids',(SELECT coalesce(jsonb_agg(DISTINCT value),'[]') FROM jsonb_array_elements((entitlement->'client_ids')||jsonb_build_array(client_))),'send',coalesce((entitlement->>'send')::boolean,false) OR send_,'docs',coalesce((entitlement->>'docs')::boolean,false) OR docs_),revision=revision+1 WHERE tenant_id=NEW.tenant_id AND principal_id=NEW.principal_id AND role='agent' AND revoked_at IS NULL;
 RETURN NEW;
END$$;
CREATE TRIGGER enrolled_agent_delegation AFTER INSERT ON scopes FOR EACH ROW EXECUTE FUNCTION enrolled_agent_delegation();

DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['connected_agents','agent_enrollments','agent_enrollment_events'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING(tenant_id=current_tenant()) WITH CHECK(tenant_id=current_tenant())',n);EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
END LOOP;END$$;
REVOKE ALL ON FUNCTION agent_public_view(connected_agents),enrollment_public_view(agent_enrollments),agent_enrollment_command(text,text,jsonb),agent_pairing_public(text,jsonb),agent_token_identity(text),agent_enrollment_read(text,uuid),enrolled_agent_delegation() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_enrollment_command(text,text,jsonb),agent_pairing_public(text,jsonb),agent_token_identity(text),agent_enrollment_read(text,uuid) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('017_agent_enrollment');
COMMIT;
