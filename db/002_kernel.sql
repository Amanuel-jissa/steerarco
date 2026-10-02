-- Phase 1 reviewed local kernel. Apply after the unchanged structural migration.
BEGIN;
SET search_path=steerarco,pg_catalog;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_api') THEN CREATE ROLE steerarco_api NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_worker') THEN CREATE ROLE steerarco_worker NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_broker') THEN CREATE ROLE steerarco_broker NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_recovery') THEN CREATE ROLE steerarco_recovery NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_writer') THEN CREATE ROLE steerarco_writer NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='steerarco_janitor') THEN CREATE ROLE steerarco_janitor NOLOGIN; END IF;
END $$;
ALTER TABLE roots ADD COLUMN fixture_config jsonb NOT NULL DEFAULT '{}';
ALTER TABLE operations ADD COLUMN replay_requested boolean NOT NULL DEFAULT false;
ALTER TABLE roots ADD COLUMN allowed_slots text[] NOT NULL DEFAULT ARRAY['invoice-send-primary'];
ALTER TABLE operations ADD COLUMN binding jsonb NOT NULL DEFAULT '{}';
ALTER TABLE operations ADD COLUMN manifest jsonb NOT NULL DEFAULT '{}';
ALTER TABLE operations ADD COLUMN plan jsonb NOT NULL DEFAULT '{}';
ALTER TABLE operations ADD COLUMN source_versions jsonb NOT NULL DEFAULT '{}';
ALTER TABLE operations ADD COLUMN request_bytes bigint NOT NULL DEFAULT 0 CHECK(request_bytes>=0);
ALTER TABLE operations ADD COLUMN requested_by uuid;
CREATE TABLE receipt_conflicts(tenant_id uuid NOT NULL, conflict_id uuid NOT NULL DEFAULT gen_random_uuid(),operation_id uuid NOT NULL,evidence jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(tenant_id,conflict_id),FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE schema_migrations(version text PRIMARY KEY,installed_at timestamptz NOT NULL DEFAULT now());
INSERT INTO schema_migrations(version) VALUES('002_kernel');
CREATE FUNCTION current_tenant() RETURNS uuid LANGUAGE sql STABLE AS $$SELECT nullif(current_setting('steerarco.tenant_id',true),'')::uuid$$;
CREATE FUNCTION current_principal() RETURNS uuid LANGUAGE sql STABLE AS $$SELECT nullif(current_setting('steerarco.principal_id',true),'')::uuid$$;
CREATE FUNCTION fail(code text) RETURNS void LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION USING MESSAGE=code,ERRCODE='P0001'; END $$;
CREATE FUNCTION quantity(v text) RETURNS bigint LANGUAGE plpgsql IMMUTABLE AS $$ BEGIN
 IF v IS NULL OR v !~ '^(0|[1-9][0-9]*)$' OR length(v)>19 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 RETURN v::bigint;
END $$;
CREATE FUNCTION gate(human boolean DEFAULT false) RETURNS memberships LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE m memberships; BEGIN
 PERFORM 1 FROM tenants WHERE tenant_id=current_tenant() FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM 1 FROM memberships WHERE tenant_id=current_tenant() ORDER BY principal_id,role FOR SHARE;
 SELECT * INTO m FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND revoked_at IS NULL ORDER BY role LIMIT 1 FOR SHARE;
 IF NOT FOUND OR m.role NOT IN('owner','admin','reviewer','agent','service','viewer') OR (human AND (m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer'))) THEN PERFORM fail('POLICY_DENIED'); END IF;
 RETURN m;
END $$;
CREATE FUNCTION require_service() RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ DECLARE m memberships; BEGIN m:=gate(); IF m.principal_kind<>'SERVICE' THEN PERFORM fail('POLICY_DENIED'); END IF; END $$;
CREATE FUNCTION lock_chain(t uuid,r uuid,s uuid) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ BEGIN
 PERFORM 1 FROM roots WHERE tenant_id=t AND root_id=r FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 -- All scopes in a root are locked in full-key order. Root mutex prevents phantoms.
 PERFORM 1 FROM scopes WHERE tenant_id=t AND root_id=r ORDER BY scope_id FOR UPDATE;
 IF NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND root_id=r AND scope_id=s) THEN PERFORM fail('NOT_FOUND'); END IF;
 PERFORM 1 FROM tenant_quotas WHERE tenant_id=t ORDER BY dimension FOR UPDATE;
 PERFORM 1 FROM budgets WHERE tenant_id=t AND scope_id IN(SELECT scope_id FROM scopes WHERE tenant_id=t AND root_id=r) ORDER BY scope_id,dimension FOR UPDATE;
END $$;
CREATE FUNCTION ancestor_ids(t uuid,s uuid) RETURNS TABLE(scope_id uuid) LANGUAGE sql STABLE SET search_path=steerarco,pg_catalog AS $$
 WITH RECURSIVE a AS(SELECT scope_id,parent_scope_id FROM scopes WHERE tenant_id=t AND scope_id=s UNION ALL SELECT p.scope_id,p.parent_scope_id FROM scopes p JOIN a ON p.scope_id=a.parent_scope_id WHERE p.tenant_id=t) SELECT scope_id FROM a
$$;
CREATE FUNCTION ledger_hold(t uuid,r uuid,s uuid,op uuid,ob uuid,dim text,q bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE a record;b budgets; tq tenant_quotas; BEGIN
 IF q<0 OR ((op IS NULL)=(ob IS NULL)) THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 IF op IS NOT NULL AND EXISTS(SELECT FROM reservations WHERE tenant_id=t AND operation_id=op AND dimension=dim) THEN RETURN; END IF;
 IF ob IS NOT NULL AND EXISTS(SELECT FROM reservations WHERE tenant_id=t AND obligation_id=ob AND dimension=dim) THEN RETURN; END IF;
 SELECT * INTO tq FROM tenant_quotas WHERE tenant_id=t AND dimension=dim;
 IF NOT FOUND OR q>tq.approved-tq.spent-tq.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
 FOR a IN SELECT scope_id FROM ancestor_ids(t,s) ORDER BY scope_id LOOP
  SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=a.scope_id AND dimension=dim;
  IF NOT FOUND OR q>b.approved-b.spent-b.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
  INSERT INTO reservations VALUES(t,gen_random_uuid(),op,ob,NULL,a.scope_id,dim,q,'HELD');
  UPDATE budgets SET held=held+q WHERE tenant_id=t AND scope_id=a.scope_id AND dimension=dim;
 END LOOP;
 INSERT INTO tenant_reservations VALUES(t,gen_random_uuid(),op,ob,NULL,dim,q,'HELD');
 UPDATE tenant_quotas SET held=held+q WHERE tenant_id=t AND dimension=dim;
END $$;
CREATE FUNCTION ledger_settle(t uuid,op uuid,ob uuid,spend boolean) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ DECLARE x record; BEGIN
 FOR x IN SELECT * FROM reservations WHERE tenant_id=t AND ((op IS NOT NULL AND operation_id=op) OR (ob IS NOT NULL AND obligation_id=ob)) AND state='HELD' ORDER BY scope_id,dimension FOR UPDATE LOOP
  UPDATE budgets SET held=held-x.quantity,spent=spent+CASE WHEN spend THEN x.quantity ELSE 0 END WHERE tenant_id=t AND scope_id=x.scope_id AND dimension=x.dimension;
  UPDATE reservations SET state=CASE WHEN spend THEN 'SETTLED'::reservation_state ELSE 'RELEASED'::reservation_state END WHERE tenant_id=t AND reservation_id=x.reservation_id;
 END LOOP;
 FOR x IN SELECT * FROM tenant_reservations WHERE tenant_id=t AND ((op IS NOT NULL AND operation_id=op) OR (ob IS NOT NULL AND obligation_id=ob)) AND state='HELD' ORDER BY dimension FOR UPDATE LOOP
  UPDATE tenant_quotas SET held=held-x.quantity,spent=spent+CASE WHEN spend THEN x.quantity ELSE 0 END WHERE tenant_id=t AND dimension=x.dimension;
  UPDATE tenant_reservations SET state=CASE WHEN spend THEN 'SETTLED'::reservation_state ELSE 'RELEASED'::reservation_state END WHERE tenant_id=t AND reservation_id=x.reservation_id;
 END LOOP;
END $$;
CREATE FUNCTION ledger_charge(t uuid,s uuid,dim text,q bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ DECLARE x record; b budgets;tq tenant_quotas;BEGIN
 IF q<0 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 SELECT * INTO tq FROM tenant_quotas WHERE tenant_id=t AND dimension=dim;
 IF NOT FOUND OR q>tq.approved-tq.spent-tq.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
 FOR x IN SELECT scope_id FROM ancestor_ids(t,s) ORDER BY scope_id LOOP
  SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=x.scope_id AND dimension=dim;
  IF NOT FOUND OR q>b.approved-b.spent-b.held THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
  UPDATE budgets SET spent=spent+q WHERE tenant_id=t AND scope_id=x.scope_id AND dimension=dim;
 END LOOP;
 UPDATE tenant_quotas SET spent=spent+q WHERE tenant_id=t AND dimension=dim;
END $$;
CREATE FUNCTION append_event(t uuid,r uuid,k text,b jsonb) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ DECLARE n bigint;e uuid:=gen_random_uuid();BEGIN
 UPDATE roots SET next_event_seq=next_event_seq+1 WHERE tenant_id=t AND root_id=r RETURNING next_event_seq-1 INTO n;
 INSERT INTO events VALUES(t,r,e,n,k,b,clock_timestamp()); INSERT INTO outbox(tenant_id,event_id) VALUES(t,e); RETURN e;
END $$;
CREATE FUNCTION operation_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
 IF (to_jsonb(NEW)-ARRAY['state','fence','attempt_count','dispatch_committed_at','first_attempt_at','lease_owner','lease_expires_at','replay_requested']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','fence','attempt_count','dispatch_committed_at','first_attempt_at','lease_owner','lease_expires_at','replay_requested']) THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
 IF NEW.state<>OLD.state AND NOT (
 (OLD.state='PROPOSED' AND NEW.state IN('RESERVED','CANCELLED_NO_ATTEMPT')) OR
 (OLD.state='RESERVED' AND NEW.state IN('DISPATCH_COMMITTED','CANCELLED_NO_ATTEMPT')) OR
 (OLD.state='DISPATCH_COMMITTED' AND NEW.state IN('ATTEMPT_STARTED','CANCELLED_NO_ATTEMPT')) OR
 (OLD.state='ATTEMPT_STARTED' AND NEW.state IN('SUCCEEDED','FAILED_NO_EFFECT','OUTCOME_UNKNOWN')) OR
 (OLD.state='OUTCOME_UNKNOWN' AND NEW.state IN('ATTEMPT_STARTED','SUCCEEDED','FAILED_NO_EFFECT','CONSERVATIVE_SPENT'))
 ) THEN PERFORM fail('INVALID_TRANSITION'); END IF;
 IF NEW.fence<OLD.fence OR NEW.attempt_count<OLD.attempt_count OR NEW.attempt_count>OLD.attempt_count+1 THEN PERFORM fail('LEASE_FENCED'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER operations_immutable BEFORE UPDATE ON operations FOR EACH ROW EXECUTE FUNCTION operation_immutable();
CREATE FUNCTION immutable_row() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN PERFORM fail('IMMUTABLE_RECORD');RETURN NULL;END$$;
DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['contract_revisions','confirmations','approvals','review_challenges','events','receipts','command_dedup','versions','policy_versions'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n);
END LOOP;END$$;
CREATE FUNCTION live_gate(o operations,needs_approval boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE r roots;a approvals;c connector_configs; m memberships; b jsonb; contract jsonb; inv invoice_versions; BEGIN
 SELECT * INTO r FROM roots WHERE tenant_id=o.tenant_id AND root_id=o.root_id;
 SELECT body INTO contract FROM contract_revisions WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=r.current_revision;
 IF NOT coalesce((SELECT (body->>'send')::boolean FROM policy_versions WHERE tenant_id=o.tenant_id AND epoch=o.policy_epoch),false) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM operations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND operation_id<>o.operation_id AND mode='FORWARD' AND state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
 IF EXISTS(SELECT FROM tenants WHERE tenant_id=o.tenant_id AND (stopped OR policy_epoch<>o.policy_epoch)) OR r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF r.current_revision<>o.contract_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
 IF clock_timestamp()>=r.deadline OR clock_timestamp()>=o.retry_until THEN PERFORM fail('RETRY_WINDOW_CLOSED'); END IF;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=o.contract_revision) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF EXISTS(SELECT FROM scopes WHERE tenant_id=o.tenant_id AND scope_id IN(SELECT scope_id FROM ancestor_ids(o.tenant_id,o.scope_id)) AND revoked_at IS NOT NULL) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF o.requested_by IS NOT NULL AND NOT EXISTS(SELECT FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=o.requested_by AND revoked_at IS NULL AND role IN('owner','admin','reviewer','agent') AND coalesce((entitlement->>'send')::boolean,false)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 PERFORM 1 FROM contacts WHERE tenant_id=o.tenant_id AND contact_id=(o.source_versions->>'contact_id')::uuid FOR SHARE;
 PERFORM 1 FROM current_invoice_pointer WHERE tenant_id=o.tenant_id AND client_id=(o.source_versions->>'client_id')::uuid FOR SHARE;
 SELECT * INTO c FROM connector_configs WHERE tenant_id=o.tenant_id AND config_digest=o.adapter_config_digest AND enabled ORDER BY config_revision DESC LIMIT 1;
 IF NOT FOUND THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF o.source_versions ? 'contact_id' AND NOT EXISTS(SELECT FROM contacts WHERE tenant_id=o.tenant_id AND contact_id=(o.source_versions->>'contact_id')::uuid AND revision=quantity(o.source_versions->>'contact_revision')) THEN PERFORM fail('VERSION_CHANGED'); END IF;
 IF o.source_versions ? 'client_id' THEN
  SELECT * INTO inv FROM invoice_versions WHERE tenant_id=o.tenant_id AND client_id=(o.source_versions->>'client_id')::uuid AND version_id=(o.source_versions->>'invoice_version_id')::uuid AND approved;
  IF NOT FOUND THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF contract->'freshness'->>'mode'='SNAPSHOT' THEN
   IF contract->'freshness'->>'snapshot_invoice_version'<>o.source_versions->>'invoice_version_id' THEN PERFORM fail('VERSION_CHANGED'); END IF;
  ELSIF contract->'freshness'->>'mode'='LOCAL_CURRENT_AT_COMMIT' THEN
   IF NOT EXISTS(SELECT FROM current_invoice_pointer WHERE tenant_id=o.tenant_id AND client_id=inv.client_id AND version_id=inv.version_id AND catalog_revision=quantity(o.source_versions->>'catalog_revision') AND complete) THEN PERFORM fail('VERSION_CHANGED'); END IF;
   IF inv.synced_at+quantity(contract->'freshness'->>'max_sync_age_seconds')*interval '1 second'<=clock_timestamp() THEN PERFORM fail('STALE_EVIDENCE'); END IF;
  ELSE PERFORM fail('UNKNOWN_CRITICAL_FACT'); END IF;
 END IF;
 IF needs_approval THEN
  SELECT * INTO a FROM approvals WHERE tenant_id=o.tenant_id AND operation_id=o.operation_id AND decision='APPROVE';
  IF NOT FOUND THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
  IF a.binding_digest<>o.binding_digest OR a.policy_epoch<>o.policy_epoch THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  SELECT * INTO m FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=a.actor_id AND principal_kind='HUMAN' AND role IN('owner','admin','reviewer') AND coalesce((entitlement->>'send')::boolean,false) AND revision=a.entitlement_revision AND revoked_at IS NULL ORDER BY role LIMIT 1 FOR SHARE;
  IF NOT FOUND THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF (o.state IN('PROPOSED','RESERVED') AND clock_timestamp()>=a.commit_before) OR clock_timestamp()>=a.retry_until THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
 END IF;
END $$;
CREATE FUNCTION kernel_command(route text,command_key text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE er jsonb; t uuid:=current_tenant(); actor uuid:=current_principal(); m memberships; r roots; o operations; a approvals; rv review_challenges; b budgets; parent scopes;
 id uuid; sid uuid; opid uuid; tid uuid; n bigint; d text; q bigint; response jsonb; old command_dedup; request_hash text; rec record; outcome operation_state; cfg connector_configs;
BEGIN
 m:=gate();
 IF route NOT IN('attempt','finish','recover','resource') AND NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF command_key IS NULL OR command_key !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 request_hash:=encode(sha256(convert_to(p::text,'UTF8')),'hex');
 -- Transaction-level dedup mutex has rank zero: no command acquires it after entity locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||route||command_key,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND command_dedup.route=kernel_command.route AND command_dedup.command_key=kernel_command.command_key;
 IF FOUND THEN
  IF old.request_digest<>request_hash THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  RETURN old.response_reference;
 END IF;
 IF m.role='viewer' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF route='draft' THEN
  id:=(p->>'root_id')::uuid;sid:=(p->>'scope_id')::uuid;
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') OR NOT (m.entitlement->'client_ids' @> jsonb_build_array(p->'contract'->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF (p->>'deadline')::timestamptz<=clock_timestamp() THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  INSERT INTO roots(tenant_id,root_id,owner_id,current_revision,root_scope_id,lifecycle,outcome,deadline,allowed_slots,fixture_config)
  VALUES(t,id,actor,1,sid,'DRAFT','UNDECIDED',(p->>'deadline')::timestamptz,coalesce(ARRAY(SELECT jsonb_array_elements_text(p->'allowed_slots')),ARRAY['invoice-send-primary']),coalesce(p->'fixture_config','{}'));
  INSERT INTO contract_revisions VALUES(t,id,1,p->'contract',(p->>'contract_digest')::digest256,now());
  INSERT INTO scopes VALUES(t,id,sid,NULL,0,actor,coalesce(p->'contract'->'scope','{}'),NULL);
  FOREACH d IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP
   q:=quantity(p->'budgets'->>d);INSERT INTO budgets(tenant_id,scope_id,dimension,approved) VALUES(t,sid,d,q);
  END LOOP;
  PERFORM append_event(t,id,'task.drafted','{}');response:=jsonb_build_object('root_id',id,'scope_id',sid,'revision','1','state','DRAFT');
 ELSIF route IN('confirm','cancel','delegate','amend_budget','revoke_scope','pause','resume','read') THEN
  id:=(p->>'root_id')::uuid;SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;PERFORM lock_chain(t,id,r.root_scope_id);
  SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF r.owner_id<>actor AND m.role<>'admin' THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p ? 'expected_revision' AND quantity(p->>'expected_revision')<>r.current_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF route='confirm' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF r.lifecycle<>'DRAFT' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF NOT EXISTS(SELECT FROM contract_revisions WHERE tenant_id=t AND root_id=id AND revision=r.current_revision AND digest=p->>'contract_digest') THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   INSERT INTO confirmations VALUES(t,id,r.current_revision,actor,p->>'challenge_digest',p->>'contract_digest',clock_timestamp());
   UPDATE roots SET lifecycle='CONFIRMED' WHERE tenant_id=t AND root_id=id;
  ELSIF route='delegate' THEN
   SELECT * INTO parent FROM scopes WHERE tenant_id=t AND root_id=id AND scope_id=(p->>'parent_scope_id')::uuid;
   IF NOT FOUND OR parent.depth>=4 OR parent.revoked_at IS NOT NULL THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=(p->>'principal_id')::uuid AND revoked_at IS NULL) THEN PERFORM fail('POLICY_DENIED'); END IF;
   -- Phase1 only equal or narrower explicit JSON object scopes; no new authority keys.
   IF NOT parent.scope_body @> coalesce(p->'scope','{}') THEN PERFORM fail('POLICY_DENIED'); END IF;
   sid:=(p->>'scope_id')::uuid;INSERT INTO scopes VALUES(t,id,sid,parent.scope_id,parent.depth+1,(p->>'principal_id')::uuid,p->'scope',NULL);
   FOREACH d IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP
    q:=quantity(p->'budgets'->>d);SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=parent.scope_id AND dimension=d;
    IF q>b.approved THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
    INSERT INTO budgets(tenant_id,scope_id,dimension,approved) VALUES(t,sid,d,q);
   END LOOP;
  ELSIF route='amend_budget' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   sid:=(p->>'scope_id')::uuid;d:=p->>'dimension';q:=quantity(p->>'approved');
   SELECT * INTO b FROM budgets WHERE tenant_id=t AND scope_id=sid AND dimension=d;
   IF NOT FOUND OR NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND root_id=id AND scope_id=sid) THEN PERFORM fail('NOT_FOUND'); END IF;
   IF q<b.spent OR b.held>q-b.spent THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
   -- Conservative Phase1 accepts reductions only; authority expansion requires semantic amendment workflow.
   IF q>b.approved THEN PERFORM fail('AMENDMENT_REVIEW_REQUIRED'); END IF;
   UPDATE budgets SET approved=q,revision=revision+1 WHERE tenant_id=t AND scope_id=sid AND dimension=d;
  ELSIF route='revoke_scope' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   UPDATE scopes SET revoked_at=clock_timestamp() WHERE tenant_id=t AND root_id=id AND scope_id=(p->>'scope_id')::uuid;
  ELSIF route='cancel' THEN
   UPDATE roots SET lifecycle='STOP_REQUESTED',outcome='CANCELLED' WHERE tenant_id=t AND root_id=id;
   FOR o IN SELECT * FROM operations WHERE tenant_id=t AND root_id=id ORDER BY operation_id FOR UPDATE LOOP
    IF o.attempt_count=0 AND o.state IN('PROPOSED','RESERVED','DISPATCH_COMMITTED') THEN
     PERFORM ledger_settle(t,o.operation_id,NULL,false);
     UPDATE operations SET state='CANCELLED_NO_ATTEMPT',fence=fence+1 WHERE tenant_id=t AND operation_id=o.operation_id;
     UPDATE tickets SET state='REVOKED' WHERE tenant_id=t AND operation_id=o.operation_id AND state='UNUSED';
    END IF;
   END LOOP;
  ELSIF route='read' THEN
   IF NOT coalesce((m.entitlement->>'send')::boolean,false) THEN PERFORM fail('POLICY_DENIED'); END IF;
   PERFORM ledger_charge(t,r.root_scope_id,'read_calls',1);
  ELSIF route='pause' THEN
   IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR r.outcome<>'UNDECIDED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   UPDATE roots SET lifecycle='PAUSED_EVIDENCE' WHERE tenant_id=t AND root_id=id;
  ELSE
   IF r.lifecycle NOT IN('PAUSED_REVIEW','PAUSED_EVIDENCE') OR r.outcome<>'UNDECIDED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   UPDATE roots SET lifecycle='CONFIRMED' WHERE tenant_id=t AND root_id=id;
  END IF;
  PERFORM append_event(t,id,'task.'||route,jsonb_build_object('actor_id',actor));response:=jsonb_build_object('root_id',id,'revision',r.current_revision::text);
 ELSIF route='resource' THEN
  PERFORM require_service();IF NOT (pg_has_role(session_user,'steerarco_writer','member') OR pg_has_role(session_user,'steerarco_recovery','member')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  id:=(p->>'resource_id')::uuid;
  INSERT INTO dependency_resources(tenant_id,resource_id,kind,storage_generation,storage_locator,digest,byte_length,verified_at) VALUES(t,id,p->>'kind',(p->>'storage_generation')::uuid,p->>'storage_locator',p->>'digest',quantity(p->>'byte_length'),clock_timestamp());
  response:=jsonb_build_object('resource_id',id);
 ELSIF route='propose' THEN
  id:=(p->>'root_id')::uuid;sid:=(p->>'scope_id')::uuid;opid:=(p->>'operation_id')::uuid;
  PERFORM lock_chain(t,id,sid);SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=id;
  IF r.owner_id<>actor AND m.role<>'admin' AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=sid AND principal_id=actor) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR NOT (p->>'slot_name'=ANY(r.allowed_slots)) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p->'binding'->>'tenant_id' IS DISTINCT FROM t::text OR p->'binding'->>'mode'<>'FORWARD' OR p->'binding'->>'effect_slot' IS DISTINCT FROM p->>'slot_name' OR p->'binding'->'action'->>'digest' IS DISTINCT FROM p->>'action_digest' OR p->'binding'->'payload'->>'blob_id' IS DISTINCT FROM p->>'payload_resource_id' OR p->'binding'->'payload'->>'byte_length' IS DISTINCT FROM p->>'request_bytes' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  FOREACH d IN ARRAY ARRAY['root_id','scope_id','operation_id','node_id','generation','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key'] LOOP
   IF p->'binding'->>d IS DISTINCT FROM p->>d THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  END LOOP;
  IF p->'manifest'->>'tenant_id' IS DISTINCT FROM t::text OR p->'manifest'->>'root_id' IS DISTINCT FROM id::text THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=sid AND scope_body->'to'=p->'manifest'->'to' AND scope_body->'cc'=p->'manifest'->'cc' AND scope_body->'bcc'=p->'manifest'->'bcc' AND scope_body->'client_ids' @> jsonb_build_array(p->'source_versions'->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF jsonb_array_length(p->'manifest'->'to')<>1 OR p->'manifest'->'cc'<>'[]'::jsonb OR p->'manifest'->'bcc'<>'[]'::jsonb OR p->'manifest'->'headers'<>'{}'::jsonb OR p->'manifest'->>'sender_mailbox'<>'accounts@example.test' THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF NOT EXISTS(SELECT FROM scopes, jsonb_array_elements(scope_body->'allowed_actions') a WHERE tenant_id=t AND scope_id=sid AND a->>'name'='mail.send' AND a->>'digest'=p->>'action_digest') THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF NOT EXISTS(SELECT FROM contacts WHERE tenant_id=t AND contact_id=(p->'source_versions'->>'contact_id')::uuid AND client_id=(p->'source_versions'->>'client_id')::uuid AND mailbox=p->'manifest'->'to'->>0) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p->'manifest'->>'invoice_version_id' IS DISTINCT FROM p->'source_versions'->>'invoice_version_id' OR p->'manifest'->>'catalog_revision' IS DISTINCT FROM p->'source_versions'->>'catalog_revision' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF quantity(p->>'contract_revision')<>r.current_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND operation_id=opid) THEN
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid;
   IF o.binding_digest<>p->>'binding_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   response:=to_jsonb(o);
  ELSE
   IF EXISTS(SELECT FROM effect_slots WHERE tenant_id=t AND root_id=id AND slot_name=p->>'slot_name') THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
   IF quantity(p->>'generation')<>1 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   INSERT INTO effect_slots VALUES(t,id,p->>'slot_name',1);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=(p->>'payload_resource_id')::uuid AND state='LIVE' AND verified_at IS NOT NULL AND digest=p->'binding'->'payload'->>'sha256' AND byte_length=quantity(p->>'request_bytes') FOR UPDATE;
   IF NOT FOUND THEN PERFORM fail('RESOURCE_DELETING'); END IF;
   INSERT INTO operations(tenant_id,root_id,scope_id,operation_id,mode,slot_name,generation,node_id,action_digest,contract_revision,plan_revision,policy_epoch,request_digest,binding_digest,payload_resource_id,adapter_config_digest,provider_key,state,retry_until,binding,manifest,plan,source_versions,request_bytes,requested_by)
   VALUES(t,id,sid,opid,'FORWARD',p->>'slot_name',1,(p->>'node_id')::uuid,p->>'action_digest',quantity(p->>'contract_revision'),quantity(p->>'plan_revision'),quantity(p->>'policy_epoch'),p->>'request_digest',p->>'binding_digest',(p->>'payload_resource_id')::uuid,p->>'adapter_config_digest',p->>'provider_key','PROPOSED',(p->>'retry_until')::timestamptz,p->'binding',p->'manifest',p->'plan',coalesce(p->'source_versions','{}'),quantity(p->>'request_bytes'),actor);
   INSERT INTO dependency_pins VALUES(t,gen_random_uuid(),(p->>'payload_resource_id')::uuid,opid,NULL,true);
   FOR er IN SELECT * FROM jsonb_array_elements(coalesce(p->'evidence_records','[]')) LOOP
    IF er->>'tenant_id'<>t::text OR er->>'writer_id'<>'fixture.renderer' OR er->>'truth'<>'TRUE' THEN PERFORM fail('POLICY_DENIED'); END IF;
    INSERT INTO evidence(tenant_id,evidence_id,body,digest,writer_id,expires_at) VALUES(t,(er->>'evidence_id')::uuid,er,er->>'integrity_digest',er->>'writer_id',(er->>'expires_at')::timestamptz);
   END LOOP;
   INSERT INTO review_challenges VALUES(t,(p->>'review_id')::uuid,opid,p->>'binding_digest',p->>'nonce_digest',least(clock_timestamp()+interval '15 minutes',r.deadline));
   UPDATE roots SET lifecycle='PAUSED_REVIEW' WHERE tenant_id=t AND root_id=id;
   PERFORM append_event(t,id,'review.requested',jsonb_build_object('operation_id',opid));
   response:=jsonb_build_object('operation_id',opid,'review_id',p->>'review_id','state','PROPOSED','binding_digest',p->>'binding_digest');
  END IF;
 ELSIF route IN('approve','reserve','commit','attempt','finish','recover','cancel_operation','replay') THEN
  opid:=(p->>'operation_id')::uuid;SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,o.root_id,o.scope_id);
  SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=opid FOR UPDATE;
  IF route NOT IN('attempt','finish','recover') AND m.role<>'admin' AND NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=o.root_id AND owner_id=actor) AND NOT EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id=o.scope_id AND principal_id=actor) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF p ? 'binding_digest' AND o.binding_digest<>p->>'binding_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  IF route='approve' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF o.state<>'PROPOSED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   SELECT * INTO rv FROM review_challenges WHERE tenant_id=t AND operation_id=opid AND review_id=(p->>'review_id')::uuid;
   IF NOT FOUND OR rv.nonce_digest<>p->>'nonce_digest' OR rv.binding_digest<>p->>'binding_digest' THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   IF rv.expires_at<=clock_timestamp() THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
   SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=o.root_id;
   IF (p->>'commit_before')::timestamptz>r.deadline OR (p->>'retry_until')::timestamptz>o.retry_until OR quantity(p->>'max_request_bytes')<>o.request_bytes OR quantity(p->>'max_attempts')<1 THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   INSERT INTO approvals VALUES(t,gen_random_uuid(),rv.review_id,opid,actor,o.binding_digest,coalesce(p->>'decision','APPROVE'),o.policy_epoch,m.revision,clock_timestamp(),(p->>'commit_before')::timestamptz,(p->>'retry_until')::timestamptz,quantity(p->>'max_attempts'),quantity(p->>'max_request_bytes'));
   PERFORM append_event(t,o.root_id,'review.decided',jsonb_build_object('operation_id',opid));
  ELSIF route='reserve' THEN
   PERFORM live_gate(o);
   IF o.state='PROPOSED' THEN
    PERFORM ledger_hold(t,o.root_id,o.scope_id,opid,NULL,'send_ops',1);
    UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=opid;
    tid:=gen_random_uuid();INSERT INTO tickets VALUES(t,tid,opid,encode(sha256(convert_to(tid::text,'UTF8')),'hex'),clock_timestamp()+interval '30 seconds','UNUSED');
    PERFORM append_event(t,o.root_id,'reservation.held',jsonb_build_object('operation_id',opid));
   ELSE SELECT ticket_id INTO tid FROM tickets WHERE tenant_id=t AND operation_id=opid AND state='UNUSED'; END IF;
  ELSIF route='commit' THEN
   IF o.state<>'RESERVED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM live_gate(o);
   UPDATE tickets SET state='CONSUMED' WHERE tenant_id=t AND operation_id=opid AND ticket_id=(p->>'ticket_id')::uuid AND state='UNUSED' AND expires_at>clock_timestamp();
   IF NOT FOUND THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
   UPDATE operations SET state='DISPATCH_COMMITTED',dispatch_committed_at=clock_timestamp() WHERE tenant_id=t AND operation_id=opid;
   UPDATE roots SET lifecycle='RUNNING' WHERE tenant_id=t AND root_id=o.root_id;
   PERFORM append_event(t,o.root_id,'dispatch.committed',jsonb_build_object('operation_id',opid));
  ELSIF route='replay' THEN
   IF o.state<>'OUTCOME_UNKNOWN' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM live_gate(o);
   IF NOT EXISTS(SELECT FROM connector_configs WHERE tenant_id=t AND config_digest=o.adapter_config_digest AND enabled AND capabilities->>'safe_ambiguity_replay'='true') THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   UPDATE operations SET replay_requested=true WHERE tenant_id=t AND operation_id=opid;
   PERFORM append_event(t,o.root_id,'operation.replay_requested',jsonb_build_object('operation_id',opid));
  ELSIF route='attempt' THEN
   PERFORM require_service();IF NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF o.state NOT IN('DISPATCH_COMMITTED','OUTCOME_UNKNOWN') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF quantity(p->>'expected_fence')<>o.fence THEN PERFORM fail('LEASE_FENCED'); END IF;
   PERFORM live_gate(o);
   SELECT * INTO a FROM approvals WHERE tenant_id=t AND operation_id=opid AND decision='APPROVE';
   IF o.attempt_count>=a.max_attempts OR o.request_bytes>a.max_request_bytes THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
   SELECT * INTO cfg FROM connector_configs WHERE tenant_id=t AND config_digest=o.adapter_config_digest AND enabled ORDER BY config_revision DESC LIMIT 1;
   IF o.state='OUTCOME_UNKNOWN' AND NOT o.replay_requested THEN PERFORM fail('REPLAY_NOT_REQUESTED'); END IF;
   IF o.state='OUTCOME_UNKNOWN' AND NOT coalesce((cfg.capabilities->>'safe_ambiguity_replay')::boolean,false) THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   IF o.first_attempt_at IS NOT NULL AND cfg.capabilities ? 'window_seconds' AND clock_timestamp()>=o.first_attempt_at+quantity(cfg.capabilities->>'window_seconds')*interval '1 second' THEN PERFORM fail('RETRY_WINDOW_CLOSED'); END IF;
   PERFORM ledger_charge(t,o.scope_id,'attempt_calls',1);PERFORM ledger_charge(t,o.scope_id,'app_egress_bytes',o.request_bytes);
   n:=o.attempt_count+1;
   INSERT INTO attempts VALUES(t,opid,n,o.fence+1,o.request_digest,clock_timestamp(),NULL,o.request_bytes,'STARTED');
   UPDATE operations SET state='ATTEMPT_STARTED',fence=fence+1,attempt_count=n,first_attempt_at=coalesce(first_attempt_at,clock_timestamp()),lease_owner=(p->>'worker_id')::uuid,lease_expires_at=clock_timestamp()+interval '15 seconds',replay_requested=false WHERE tenant_id=t AND operation_id=opid;
   PERFORM append_event(t,o.root_id,'attempt.started',jsonb_build_object('operation_id',opid,'number',n::text,'charged_bytes',o.request_bytes::text));
  ELSIF route='finish' THEN
   PERFORM require_service();IF NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
   n:=quantity(p->>'attempt_number');
   IF NOT EXISTS(SELECT FROM attempts WHERE tenant_id=t AND operation_id=opid AND number=n AND request_digest=o.request_digest AND fence=quantity(p->>'fence')) THEN PERFORM fail('LEASE_FENCED'); END IF;
   IF p->>'outcome' NOT IN('ACCEPTED','NO_EFFECT','UNKNOWN') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   outcome:=CASE p->>'outcome' WHEN 'ACCEPTED' THEN 'SUCCEEDED'::operation_state WHEN 'NO_EFFECT' THEN 'FAILED_NO_EFFECT'::operation_state ELSE 'OUTCOME_UNKNOWN'::operation_state END;
   IF o.state IN('SUCCEEDED','FAILED_NO_EFFECT','CONSERVATIVE_SPENT') THEN
    IF o.state<>outcome AND outcome<>'OUTCOME_UNKNOWN' THEN
     INSERT INTO receipt_conflicts(tenant_id,operation_id,evidence) VALUES(t,opid,p->'evidence');
     UPDATE roots SET health_flags=array_append(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id AND NOT 'UNCERTAIN_EFFECT'=ANY(health_flags);
     PERFORM append_event(t,o.root_id,'incident.opened',jsonb_build_object('code','RECEIPT_CONFLICT','operation_id',opid));
    END IF;
   ELSE
    IF o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
    IF outcome='OUTCOME_UNKNOWN' AND (n<>o.attempt_count OR quantity(p->>'fence')<>o.fence) THEN PERFORM fail('LEASE_FENCED'); END IF;
    INSERT INTO receipts VALUES(t,gen_random_uuid(),opid,n,CASE p->>'outcome' WHEN 'ACCEPTED' THEN 'ACCEPTED' WHEN 'NO_EFFECT' THEN 'PROVEN_NO_EFFECT' ELSE 'UNKNOWN' END,p->>'provider_message_id',coalesce(p->'evidence','{}'),encode(sha256(convert_to(coalesce(p->'evidence','{}')::text,'UTF8')),'hex'));
    UPDATE attempts SET ended_at=clock_timestamp(),outcome=p->>'outcome' WHERE tenant_id=t AND operation_id=opid AND number=n;
    IF outcome IN('SUCCEEDED','FAILED_NO_EFFECT') THEN PERFORM ledger_settle(t,opid,NULL,outcome='SUCCEEDED'); END IF;
    UPDATE operations SET state=outcome,lease_owner=NULL,lease_expires_at=NULL WHERE tenant_id=t AND operation_id=opid;
    IF outcome='SUCCEEDED' THEN
     UPDATE roots SET outcome='SUCCEEDED',lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=o.root_id;
     IF NOT EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND state='OUTCOME_UNKNOWN') THEN UPDATE roots SET health_flags=array_remove(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id; END IF;
    ELSIF outcome='FAILED_NO_EFFECT' THEN UPDATE roots SET outcome='FAILED',lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=o.root_id;
    END IF;
    IF outcome='OUTCOME_UNKNOWN' THEN UPDATE roots SET health_flags=array_append(health_flags,'UNCERTAIN_EFFECT') WHERE tenant_id=t AND root_id=o.root_id AND NOT 'UNCERTAIN_EFFECT'=ANY(health_flags); END IF;
    PERFORM append_event(t,o.root_id,'operation.'||lower(p->>'outcome'),jsonb_build_object('operation_id',opid,'number',n::text));
   END IF;
  ELSIF route='recover' THEN
   PERFORM require_service();
   IF o.state='ATTEMPT_STARTED' AND o.lease_expires_at<=clock_timestamp() THEN
    UPDATE operations SET state='OUTCOME_UNKNOWN',fence=fence+1,lease_owner=NULL,lease_expires_at=NULL WHERE tenant_id=t AND operation_id=opid;
    UPDATE attempts SET outcome='UNKNOWN',ended_at=clock_timestamp() WHERE tenant_id=t AND operation_id=opid AND number=o.attempt_count AND outcome='STARTED';
    PERFORM append_event(t,o.root_id,'operation.unknown',jsonb_build_object('operation_id',opid,'reason','LEASE_EXPIRED'));
   END IF;
  ELSE
   IF o.attempt_count<>0 OR o.state NOT IN('PROPOSED','RESERVED','DISPATCH_COMMITTED') THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   PERFORM ledger_settle(t,opid,NULL,false);UPDATE operations SET state='CANCELLED_NO_ATTEMPT',fence=fence+1 WHERE tenant_id=t AND operation_id=opid;
   UPDATE tickets SET state='REVOKED' WHERE tenant_id=t AND operation_id=opid AND state='UNUSED';
   PERFORM append_event(t,o.root_id,'operation.cancelled',jsonb_build_object('operation_id',opid));
  END IF;
  SELECT to_jsonb(operations.*) INTO response FROM operations WHERE tenant_id=t AND operation_id=opid;
  IF tid IS NOT NULL THEN response:=response||jsonb_build_object('ticket_id',tid); END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO command_dedup VALUES(t,actor,route,command_key,request_hash,response);
 RETURN response;
END $$;
CREATE FUNCTION can_read() RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
 SELECT EXISTS(SELECT FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND revoked_at IS NULL AND role IN('owner','admin','reviewer','agent','service','viewer'))
$$;
CREATE FUNCTION can_read_root(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
 SELECT EXISTS(SELECT FROM roots r JOIN memberships m ON(m.tenant_id=r.tenant_id AND m.principal_id=current_principal()) JOIN contract_revisions c ON(c.tenant_id=r.tenant_id AND c.root_id=r.root_id AND c.revision=r.current_revision)
 WHERE r.tenant_id=current_tenant() AND r.root_id=id AND m.revoked_at IS NULL AND
 ((m.principal_kind='SERVICE' AND m.role='service') OR
 (m.entitlement->'client_ids' ? (c.body->>'client_id') AND (r.owner_id=m.principal_id OR m.role='admin' OR EXISTS(SELECT FROM scopes s WHERE s.tenant_id=r.tenant_id AND s.root_id=r.root_id AND s.principal_id=m.principal_id)))))
$$;
CREATE FUNCTION can_read_client(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
 SELECT EXISTS(SELECT FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND revoked_at IS NULL AND ((principal_kind='SERVICE' AND role='service') OR entitlement->'client_ids' ? id::text))
$$;
CREATE FUNCTION can_read_operation(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$SELECT EXISTS(SELECT FROM operations WHERE tenant_id=current_tenant() AND operation_id=id AND can_read_root(root_id))$$;
CREATE FUNCTION can_read_scope(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$SELECT EXISTS(SELECT FROM scopes WHERE tenant_id=current_tenant() AND scope_id=id AND can_read_root(root_id))$$;
-- FORCE RLS remains enabled on every tenant-owned table; no runtime DML grants.
DO $$DECLARE n text;BEGIN
 FOR n IN SELECT tablename FROM pg_tables WHERE schemaname='steerarco' AND tablename<>'schema_migrations' LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
  EXECUTE format('CREATE POLICY tenant_rows ON %I USING (tenant_id=steerarco.current_tenant() AND steerarco.can_read()) WITH CHECK(tenant_id=steerarco.current_tenant())',n);
 END LOOP;
END $$;
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['roots','contract_revisions','confirmations','scopes','operations','events','obligations'] LOOP
 EXECUTE format('ALTER POLICY tenant_rows ON %I USING (tenant_id=steerarco.current_tenant() AND steerarco.can_read() AND steerarco.can_read_root(root_id))',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['review_challenges','approvals','tickets','attempts','receipts'] LOOP
 EXECUTE format('ALTER POLICY tenant_rows ON %I USING (tenant_id=steerarco.current_tenant() AND steerarco.can_read() AND steerarco.can_read_operation(operation_id))',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['budgets','reservations'] LOOP
 EXECUTE format('ALTER POLICY tenant_rows ON %I USING (tenant_id=steerarco.current_tenant() AND steerarco.can_read() AND steerarco.can_read_scope(scope_id))',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['clients','contacts','invoice_versions','current_invoice_pointer','documents'] LOOP
 EXECUTE format('ALTER POLICY tenant_rows ON %I USING (tenant_id=steerarco.current_tenant() AND steerarco.can_read() AND steerarco.can_read_client(client_id))',n);
 END LOOP;
END$$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA steerarco FROM PUBLIC;
GRANT USAGE ON SCHEMA steerarco TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer,steerarco_janitor;
GRANT EXECUTE ON FUNCTION current_tenant(),current_principal(),can_read(),can_read_root(uuid),can_read_operation(uuid),can_read_scope(uuid),can_read_client(uuid) TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer,steerarco_janitor;
GRANT EXECUTE ON FUNCTION kernel_command(text,text,jsonb) TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
GRANT SELECT ON roots,contract_revisions,confirmations,scopes,budgets,tenant_quotas,operations,review_challenges,approvals,tickets,attempts,receipts,reservations,tenant_reservations,events,outbox,obligations,documents,versions,dependency_resources,dependency_pins,receipt_conflicts,clients,contacts,invoice_versions,current_invoice_pointer TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery;
GRANT SELECT ON schema_migrations TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer,steerarco_janitor;
COMMIT;
