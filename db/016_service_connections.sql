-- Additive connected-service metadata; secrets remain authenticated ciphertext.
-- Connections confer no task authority and introduce no execution/ledger tables.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE service_connections (
 tenant_id uuid NOT NULL REFERENCES tenants, connection_id uuid NOT NULL,
 service text NOT NULL CHECK(service IN('gmail','google_calendar','github')),
 owner_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 state text NOT NULL CHECK(state IN('ACTIVE','REVOKED','DISCONNECTED')),
 account jsonb NOT NULL, scopes jsonb NOT NULL, actions jsonb NOT NULL,
 restrictions jsonb NOT NULL, health text NOT NULL,
 grant_source text NOT NULL, permission_qualification text NOT NULL,
 provider_revocation text NOT NULL DEFAULT 'NOT_REQUESTED',
 designated_test boolean NOT NULL CHECK(designated_test),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,connection_id));
CREATE TABLE service_connection_versions (
 tenant_id uuid NOT NULL, connection_id uuid NOT NULL, revision bigint NOT NULL,
 metadata jsonb NOT NULL, ciphertext text NOT NULL, changed_by uuid NOT NULL,
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,connection_id,revision),
 FOREIGN KEY(tenant_id,connection_id) REFERENCES service_connections);
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON service_connection_versions
 FOR EACH ROW EXECUTE FUNCTION immutable_row();

CREATE FUNCTION service_connection_metadata(c service_connections) RETURNS jsonb
 LANGUAGE sql IMMUTABLE SET search_path=steerarco,pg_catalog,pg_temp AS $$
 SELECT to_jsonb(c)||jsonb_build_object('revision',c.revision::text,
 'qualification','NOT_LIVE_QUALIFIED','task_authorization',false) $$;
CREATE FUNCTION service_connection_manage() RETURNS memberships LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;BEGIN
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin')
 THEN PERFORM fail('POLICY_DENIED'); END IF;
 RETURN m;
END$$;
CREATE FUNCTION service_connection_live() RETURNS void LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;BEGIN
 m:=gate();
 IF m.entitlement->>'fixture_only'='true' OR EXISTS(SELECT FROM policy_versions p JOIN tenants t USING(tenant_id)
 WHERE t.tenant_id=current_tenant() AND p.epoch=t.policy_epoch AND p.body->>'mode'='fixture')
 THEN PERFORM fail('FIXTURE_LIVE_DENIED'); END IF;
 IF NOT EXISTS(SELECT FROM policy_versions p JOIN tenants t USING(tenant_id)
 WHERE t.tenant_id=current_tenant() AND p.epoch=t.policy_epoch AND p.body->>'live_connectors'='true')
 THEN PERFORM fail('POLICY_DENIED'); END IF;
END$$;
CREATE FUNCTION service_connection_read(kind_ text,id_ text DEFAULT NULL) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;t uuid:=current_tenant();c service_connections;out_ jsonb;BEGIN
 m:=gate();
 IF kind_ IN('manage','admin') THEN m:=service_connection_manage(); IF kind_='manage' THEN PERFORM service_connection_live(); END IF; RETURN jsonb_build_object('allowed',true,'role',m.role,'principal_id',current_principal()); END IF;
 IF NOT pg_has_role(session_user,'steerarco_api','member') AND NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF kind_='list' THEN
 SELECT coalesce(jsonb_agg(service_connection_metadata(x) ORDER BY x.created_at),'[]') INTO out_
 FROM(SELECT * FROM service_connections WHERE tenant_id=t ORDER BY created_at LIMIT 100) x;
 ELSE
 SELECT * INTO c FROM service_connections WHERE tenant_id=t AND connection_id=id_::uuid;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF kind_='get' THEN out_:=service_connection_metadata(c);
 ELSIF kind_='history' THEN
 SELECT coalesce(jsonb_agg(jsonb_build_object('revision',revision::text,'metadata',metadata,
 'changed_by',changed_by,'changed_at',changed_at) ORDER BY revision),'[]') INTO out_
 FROM service_connection_versions WHERE tenant_id=t AND connection_id=c.connection_id;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 END IF;RETURN out_;
END$$;
CREATE FUNCTION service_connection_restrictions(service_ text,actions_ jsonb,r_ jsonb,account_ text) RETURNS void
 LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE supported jsonb;v jsonb;k text;BEGIN
 supported:=CASE service_
 WHEN 'gmail' THEN '["gmail.messages.list","gmail.messages.get","gmail.drafts.create","gmail.messages.send"]'::jsonb
 WHEN 'google_calendar' THEN '["google_calendar.events.list","google_calendar.events.get","google_calendar.events.create","google_calendar.events.update"]'::jsonb
 WHEN 'github' THEN '["github.repositories.get","github.issues.list","github.issues.get","github.issues.create","github.issues.update"]'::jsonb END;
 IF supported IS NULL OR jsonb_typeof(actions_) IS DISTINCT FROM 'array'
 OR jsonb_typeof(r_) IS DISTINCT FROM 'object' OR (r_-ARRAY['actions','resources'])<>'{}'::jsonb
 OR jsonb_typeof(r_->'actions') IS DISTINCT FROM 'array'
 OR jsonb_typeof(r_->'resources') IS DISTINCT FROM 'object'
 OR ((r_->'resources')-ARRAY['accounts','repositories','calendars','recipients'])<>'{}'::jsonb
 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 IF jsonb_array_length(actions_)>16 OR jsonb_array_length(r_->'actions') NOT BETWEEN 1 AND 16
 OR EXISTS(SELECT FROM jsonb_array_elements(actions_) a WHERE jsonb_typeof(a)<>'string' OR (supported ? (a#>>'{}')) IS NOT TRUE)
 OR EXISTS(SELECT FROM jsonb_array_elements(r_->'actions') a WHERE jsonb_typeof(a)<>'string' OR (actions_ ? (a#>>'{}')) IS NOT TRUE)
 THEN PERFORM fail('UNSUPPORTED_ACTION'); END IF;
 FOREACH k IN ARRAY ARRAY['accounts','repositories','calendars','recipients'] LOOP
 v:=r_->'resources'->k;
 IF jsonb_typeof(v) IS DISTINCT FROM 'array' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 IF jsonb_array_length(v)>64 OR EXISTS(SELECT FROM jsonb_array_elements(v) a WHERE jsonb_typeof(a)<>'string' OR length(a#>>'{}') NOT BETWEEN 1 AND 512)
 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 END LOOP;
 IF r_->'resources'->'accounts' IS DISTINCT FROM jsonb_build_array(account_)
 OR (service_='github' AND jsonb_array_length(r_->'resources'->'repositories')=0)
 OR (service_='google_calendar' AND jsonb_array_length(r_->'resources'->'calendars')=0)
 OR (service_='gmail' AND ((r_->'actions' ? 'gmail.messages.send') OR (r_->'actions' ? 'gmail.drafts.create')) AND jsonb_array_length(r_->'resources'->'recipients')=0)
 THEN PERFORM fail('CONNECTION_SCOPE_DENIED'); END IF;
END$$;
CREATE FUNCTION service_connection_command(route_ text,key_ text,p jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;
 c service_connections;old command_dedup;hash_ text;response jsonb;cipher_ text;ns text:='connection.'||route_;BEGIN
 m:=service_connection_manage();
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' OR octet_length(p::text)>65536 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 hash_:=kernel_semantic_digest('service-connection-command',p->'request');
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||ns||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route=ns AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>hash_ THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
 IF route_ IN('revoke','refresh_start') THEN RETURN old.response_reference||jsonb_build_object('provider_dispatch_allowed',false); END IF;
 RETURN old.response_reference; END IF;
 IF route_='create' THEN
 PERFORM service_connection_live();
 IF p->>'service' NOT IN('gmail','google_calendar','github') OR p->>'designated_test' IS DISTINCT FROM 'true'
 OR jsonb_typeof(p->'account')<>'object' OR p->'account'->>'id' IS NULL
 OR jsonb_typeof(p->'scopes')<>'array' OR jsonb_typeof(p->'actions')<>'array'
 OR jsonb_typeof(p->'restrictions')<>'object' OR length(p->>'ciphertext')<40
 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM service_connection_restrictions(p->>'service',p->'actions',p->'restrictions',p->'account'->>'id');
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'service-connections',0));
 IF (SELECT count(*) FROM service_connections WHERE tenant_id=t)>=100 THEN PERFORM fail('CONNECTION_LIMIT'); END IF;
 INSERT INTO service_connections(tenant_id,connection_id,service,owner_id,revision,state,account,scopes,actions,restrictions,health,grant_source,permission_qualification,designated_test)
 VALUES(t,(p->>'connection_id')::uuid,p->>'service',actor,1,'ACTIVE',p->'account',p->'scopes',p->'actions',p->'restrictions',p->>'health',p->>'grant_source',p->>'permission_qualification',true) RETURNING * INTO c;
 cipher_:=p->>'ciphertext';
 ELSE
 SELECT * INTO c FROM service_connections WHERE tenant_id=t AND connection_id=(p->>'connection_id')::uuid FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF c.owner_id<>actor AND m.role<>'admin' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF c.revision<>quantity(p->>'expected_revision') THEN PERFORM fail('VERSION_CHANGED'); END IF;
 SELECT ciphertext INTO cipher_ FROM service_connection_versions WHERE tenant_id=t AND connection_id=c.connection_id AND revision=c.revision;
 IF route_='restrict' THEN
 IF jsonb_typeof(p->'restrictions')<>'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM service_connection_restrictions(c.service,c.actions,p->'restrictions',c.account->>'id');
 UPDATE service_connections SET restrictions=p->'restrictions',revision=revision+1,updated_at=clock_timestamp() WHERE tenant_id=t AND connection_id=c.connection_id RETURNING * INTO c;
 ELSIF route_='refresh_start' THEN
 PERFORM service_connection_live();
 IF c.state<>'ACTIVE' OR c.health<>'HEALTHY' THEN PERFORM fail('CONNECTION_UNHEALTHY'); END IF;
 UPDATE service_connections SET health='REFRESH_UNCERTAIN',revision=revision+1,updated_at=clock_timestamp() WHERE tenant_id=t AND connection_id=c.connection_id RETURNING * INTO c;
 ELSIF route_ IN('refresh','reconnect') THEN
 PERFORM service_connection_live();
 IF c.state<>'ACTIVE' AND route_='refresh' THEN PERFORM fail('CONNECTION_REVOKED'); END IF;
 IF p->'account'->>'id' IS DISTINCT FROM c.account->>'id' THEN PERFORM fail('ACCOUNT_CHANGED'); END IF;
 IF length(p->>'ciphertext')<40 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM service_connection_restrictions(c.service,p->'actions',coalesce(p->'restrictions',c.restrictions),c.account->>'id');
 UPDATE service_connections SET state='ACTIVE',provider_revocation='NOT_REQUESTED',revision=revision+1,account=p->'account',scopes=p->'scopes',actions=p->'actions',health=p->>'health',grant_source=p->>'grant_source',permission_qualification=p->>'permission_qualification',
 restrictions=coalesce(p->'restrictions',restrictions),updated_at=clock_timestamp() WHERE tenant_id=t AND connection_id=c.connection_id RETURNING * INTO c;
 cipher_:=p->>'ciphertext';
 ELSIF route_ IN('revoke','disconnect') THEN
 UPDATE service_connections SET state=CASE WHEN route_='revoke' THEN 'REVOKED' ELSE 'DISCONNECTED' END,
 health='DISCONNECTED',provider_revocation=CASE
 WHEN route_='disconnect' THEN provider_revocation
 WHEN service='github' THEN 'OPERATOR_REQUIRED'
 WHEN EXISTS(SELECT FROM operations o WHERE o.tenant_id=t AND o.manifest->>'connection_id'=c.connection_id::text AND o.state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','DISPATCH_COMMITTED')) THEN 'DEFERRED_RECONCILIATION'
 WHEN EXISTS(SELECT FROM service_connections shared WHERE shared.tenant_id=t AND shared.owner_id=c.owner_id AND shared.service IN('gmail','google_calendar') AND shared.state='ACTIVE' AND shared.connection_id<>c.connection_id) THEN 'DEFERRED_SHARED_GRANT'
 ELSE 'UNKNOWN' END,revision=revision+1,updated_at=clock_timestamp() WHERE tenant_id=t AND connection_id=c.connection_id RETURNING * INTO c;
 ELSIF route_='revocation_result' THEN
 IF c.state<>'REVOKED' OR p->>'provider_revocation' NOT IN('REVOKED','UNKNOWN','OPERATOR_REQUIRED') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 UPDATE service_connections SET provider_revocation=p->>'provider_revocation',revision=revision+1,updated_at=clock_timestamp() WHERE tenant_id=t AND connection_id=c.connection_id RETURNING * INTO c;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 END IF;
 response:=service_connection_metadata(c);
 INSERT INTO service_connection_versions VALUES(t,c.connection_id,c.revision,response,cipher_,actor,clock_timestamp());
 INSERT INTO command_dedup VALUES(t,actor,ns,key_,hash_,response);
 IF route_ IN('revoke','refresh_start') THEN RETURN response||jsonb_build_object('provider_dispatch_allowed',true); END IF;
 RETURN response;
END$$;

-- Restart recovery for a lost API result without repeating lifecycle I/O.
CREATE FUNCTION service_connection_cached(route_ text,key_ text,request_ jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE old command_dedup;BEGIN
 PERFORM service_connection_manage();
 SELECT * INTO old FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal()
 AND route='connection.'||route_ AND command_key=key_;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF old.request_digest<>kernel_semantic_digest('service-connection-command',request_) THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
 RETURN old.response_reference;
END$$;
-- Called by existing operation gates; a connection is an additional restriction.
CREATE FUNCTION require_service_connection(t uuid,id_ uuid,rev_ bigint,action_ text,args_ jsonb) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE c service_connections;r jsonb;BEGIN
 IF t<>current_tenant() THEN PERFORM fail('POLICY_DENIED'); END IF;
 PERFORM service_connection_live();
 SELECT * INTO c FROM service_connections WHERE tenant_id=t AND connection_id=id_ FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF c.state<>'ACTIVE' THEN PERFORM fail('CONNECTION_REVOKED'); END IF;
 IF c.health<>'HEALTHY' THEN PERFORM fail('CONNECTION_UNHEALTHY'); END IF;
 IF c.revision<>rev_ THEN PERFORM fail('CONNECTION_VERSION_CHANGED'); END IF;
 IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=c.owner_id AND principal_kind='HUMAN' AND role IN('owner','admin') AND revoked_at IS NULL AND entitlement->>'fixture_only' IS DISTINCT FROM 'true') THEN PERFORM fail('CONNECTION_OWNER_REVOKED'); END IF;
 r:=c.restrictions->'resources';
 IF (c.actions ? action_) IS NOT TRUE OR (c.restrictions->'actions' ? action_) IS NOT TRUE
 OR (r->'accounts' ? (c.account->>'id')) IS NOT TRUE THEN PERFORM fail('CONNECTION_SCOPE_DENIED'); END IF;
 IF c.service='github' AND (r->'repositories' ? (args_->>'repository')) IS NOT TRUE THEN PERFORM fail('CONNECTION_SCOPE_DENIED'); END IF;
 IF c.service='google_calendar' AND (r->'calendars' ? (args_->>'calendar_id')) IS NOT TRUE THEN PERFORM fail('CONNECTION_SCOPE_DENIED'); END IF;
 IF c.service='gmail' AND action_ IN('gmail.drafts.create','gmail.messages.send') AND
 (jsonb_typeof(args_->'recipients') IS DISTINCT FROM 'array' OR jsonb_array_length(args_->'recipients')=0 OR EXISTS(SELECT FROM jsonb_array_elements_text(args_->'recipients') v WHERE (r->'recipients' ? v) IS NOT TRUE)) THEN PERFORM fail('CONNECTION_SCOPE_DENIED'); END IF;
END$$;
CREATE FUNCTION guard_service_connection() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF NEW.mode='FORWARD' AND NEW.manifest->>'schema_version'='steerarco.connected_action/1'
 AND (TG_OP='INSERT' OR NEW.state IN('RESERVED','DISPATCH_COMMITTED','ATTEMPT_STARTED')) THEN
 PERFORM require_service_connection(NEW.tenant_id,(NEW.manifest->>'connection_id')::uuid,
 quantity(NEW.manifest->>'connection_revision'),NEW.manifest->>'action',NEW.manifest->'arguments');
 END IF;RETURN NEW;
END$$;
CREATE TRIGGER connected_service_gate BEFORE INSERT OR UPDATE OF state ON operations
 FOR EACH ROW EXECUTE FUNCTION guard_service_connection();

-- Internal trusted runtime only. Ciphertext is never returned from HTTP APIs.
-- Started operation reconciliation can access its historical credential revision
-- after disconnection; this grants no new forward execution authority.
CREATE FUNCTION service_connection_secret(id_ uuid,rev_ bigint,operation_ uuid DEFAULT NULL) RETURNS text
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE c service_connections;o operations;secret_ text;m memberships;BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') AND NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT * INTO c FROM service_connections WHERE tenant_id=current_tenant() AND connection_id=id_;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF NOT ((m.principal_kind='HUMAN' AND m.role IN('owner','admin') AND (m.role='admin' OR c.owner_id=current_principal())) OR (m.principal_kind='SERVICE' AND pg_has_role(session_user,'steerarco_broker','member'))) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF operation_ IS NULL THEN
 PERFORM service_connection_live();
 IF c.state<>'ACTIVE' OR c.revision<>rev_ THEN PERFORM fail('CONNECTION_REVOKED'); END IF;
 ELSE
 SELECT * INTO o FROM operations WHERE tenant_id=current_tenant() AND operation_id=operation_;
 IF NOT FOUND OR o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','DISPATCH_COMMITTED')
 OR o.manifest->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1'
 OR o.manifest->>'connection_id' IS DISTINCT FROM id_::text
 OR o.manifest->>'connection_revision' IS DISTINCT FROM rev_::text THEN PERFORM fail('RECONCILIATION_DENIED'); END IF;
 END IF;
 SELECT ciphertext INTO secret_ FROM service_connection_versions WHERE tenant_id=current_tenant() AND connection_id=id_ AND revision=rev_;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;RETURN secret_;
END$$;
CREATE FUNCTION service_connection_dispatch(id_ uuid,rev_ bigint,action_ text,args_ jsonb,operation_ uuid) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE o operations;m memberships;BEGIN
 m:=gate();
 IF m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF NOT pg_has_role(session_user,'steerarco_api','member') AND NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT * INTO o FROM operations WHERE tenant_id=current_tenant() AND operation_id=operation_;
 IF NOT FOUND OR o.state<>'ATTEMPT_STARTED' OR o.attempt_count<1
 OR o.manifest->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1'
 OR o.manifest->>'connection_id' IS DISTINCT FROM id_::text
 OR o.manifest->>'connection_revision' IS DISTINCT FROM rev_::text
 OR o.manifest->>'action' IS DISTINCT FROM action_
 OR o.manifest->'arguments' IS DISTINCT FROM args_
 THEN PERFORM fail('DISPATCH_NOT_ADMITTED'); END IF;
 PERFORM live_gate(o);
 PERFORM require_service_connection(o.tenant_id,id_,rev_,action_,args_);
END$$;
CREATE FUNCTION service_connection_request_match(operation_ uuid,prepared_ jsonb,runtime_config_digest_ text) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE o operations;m memberships;BEGIN
 m:=gate();
 IF m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT * INTO o FROM operations WHERE tenant_id=current_tenant() AND operation_id=operation_;
 IF NOT FOUND OR o.state<>'ATTEMPT_STARTED'
 OR o.manifest->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1'
 OR jsonb_typeof(o.manifest->'provider_request') IS DISTINCT FROM 'object'
 OR o.manifest->'provider_request' IS DISTINCT FROM prepared_
 THEN PERFORM fail('APPROVED_PROVIDER_REQUEST_MISMATCH'); END IF;
 IF o.adapter_config_digest IS DISTINCT FROM runtime_config_digest_ THEN PERFORM fail('APPROVED_ADAPTER_CONFIG_CHANGED'); END IF;
 PERFORM live_gate(o);
END$$;
CREATE FUNCTION service_connection_reconcile_context(id_ uuid,rev_ bigint,action_ text,args_ jsonb,operation_ uuid) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE o operations;m memberships;c service_connections;BEGIN
 m:=gate();
 IF m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT * INTO o FROM operations WHERE tenant_id=current_tenant() AND operation_id=operation_;
 IF NOT FOUND OR o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN')
 OR o.manifest->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1'
 OR o.manifest->>'connection_id' IS DISTINCT FROM id_::text
 OR o.manifest->>'connection_revision' IS DISTINCT FROM rev_::text
 OR o.manifest->>'action' IS DISTINCT FROM action_
 OR o.manifest->'arguments' IS DISTINCT FROM args_
 THEN PERFORM fail('RECONCILIATION_DENIED'); END IF;
 SELECT * INTO c FROM service_connections WHERE tenant_id=o.tenant_id AND connection_id=id_;
 RETURN jsonb_build_object('service',c.service,
 'metadata',(SELECT v.metadata FROM service_connection_versions v WHERE v.tenant_id=o.tenant_id AND v.connection_id=id_ AND v.revision=rev_),
 'adapter_config_digest',o.adapter_config_digest,
 'provider_id',(SELECT rc.provider_message_id FROM receipts rc WHERE rc.tenant_id=o.tenant_id AND rc.operation_id=o.operation_id AND rc.provider_message_id IS NOT NULL ORDER BY rc.attempt_number DESC LIMIT 1));
END$$;
DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['service_connections','service_connection_versions'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=current_tenant()) WITH CHECK (tenant_id=current_tenant())',n);
 EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
END LOOP;END$$;
REVOKE ALL ON FUNCTION service_connection_metadata(service_connections),service_connection_manage(),service_connection_live(),service_connection_read(text,text),service_connection_command(text,text,jsonb),require_service_connection(uuid,uuid,bigint,text,jsonb),guard_service_connection(),service_connection_secret(uuid,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_connection_read(text,text),service_connection_command(text,text,jsonb),service_connection_secret(uuid,bigint,uuid),require_service_connection(uuid,uuid,bigint,text,jsonb) TO steerarco_api;
GRANT EXECUTE ON FUNCTION service_connection_read(text,text),service_connection_secret(uuid,bigint,uuid),require_service_connection(uuid,uuid,bigint,text,jsonb) TO steerarco_broker;
REVOKE ALL ON FUNCTION service_connection_dispatch(uuid,bigint,text,jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_connection_dispatch(uuid,bigint,text,jsonb,uuid) TO steerarco_api,steerarco_broker;
REVOKE ALL ON FUNCTION service_connection_restrictions(text,jsonb,jsonb,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION service_connection_cached(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_connection_cached(text,text,jsonb) TO steerarco_api;
REVOKE ALL ON FUNCTION service_connection_reconcile_context(uuid,bigint,text,jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_connection_reconcile_context(uuid,bigint,text,jsonb,uuid) TO steerarco_broker;
REVOKE ALL ON FUNCTION service_connection_request_match(uuid,jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_connection_request_match(uuid,jsonb,text) TO steerarco_broker;
INSERT INTO schema_migrations(version) VALUES('016_service_connections');
COMMIT;
