-- C1: provider-neutral exact bundles on the existing root/operation/ledger.
-- New profile only. No legacy operation or receipt changes meaning.
BEGIN;
SET search_path=steerarco,pg_catalog;

CREATE TABLE execution_bundles (
 tenant_id uuid NOT NULL, root_id uuid NOT NULL, scope_id uuid NOT NULL,
 bundle_id uuid NOT NULL, digest digest256 NOT NULL, body jsonb NOT NULL,
 contract_revision bigint NOT NULL, policy_epoch bigint NOT NULL,
 challenge_digest digest256 NOT NULL, review_until timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,bundle_id), UNIQUE(tenant_id,root_id),
 FOREIGN KEY(tenant_id,root_id,scope_id) REFERENCES scopes(tenant_id,root_id,scope_id));
CREATE TABLE bundle_approvals (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, actor_id uuid NOT NULL,
 entitlement_revision bigint NOT NULL, digest digest256 NOT NULL,
 approved_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,bundle_id), FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles);
CREATE TABLE bundle_effects (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, operation_id uuid NOT NULL,
 ordinal integer NOT NULL CHECK(ordinal BETWEEN 0 AND 1), role text NOT NULL CHECK(role IN('refund','notice')),
 dimension text NOT NULL CHECK(dimension IN('write_ops','send_ops')),
 PRIMARY KEY(tenant_id,operation_id), UNIQUE(tenant_id,bundle_id,ordinal), UNIQUE(tenant_id,bundle_id,role),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE bundle_processing (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, provider_id text,
 state text NOT NULL CHECK(state IN('UNOBSERVED','PENDING','ISSUED','FAILED','UNKNOWN')),
 observation_sequence bigint NOT NULL DEFAULT 0 CHECK(observation_sequence>=0),
 incident boolean NOT NULL DEFAULT false,
 PRIMARY KEY(tenant_id,bundle_id), FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles);
CREATE TABLE bundle_observations (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, event_id text NOT NULL,
 operation_id uuid NOT NULL, digest digest256 NOT NULL, body jsonb NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,bundle_id,event_id),
 FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);

DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['execution_bundles','bundle_approvals','bundle_effects','bundle_observations'] LOOP
  EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['execution_bundles','bundle_approvals','bundle_effects','bundle_processing','bundle_observations'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;

CREATE FUNCTION bundle_broker() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE m memberships;BEGIN
 m:=gate();
 IF m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
END$$;

CREATE FUNCTION bundle_gate(b execution_bundles, approved boolean DEFAULT true) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE r roots; a bundle_approvals; c jsonb;BEGIN
 SELECT * INTO r FROM roots WHERE tenant_id=b.tenant_id AND root_id=b.root_id;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND revision=r.current_revision;
 IF r.current_revision<>b.contract_revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
 IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW','PAUSED_EVIDENCE') OR r.outcome<>'UNDECIDED'
  OR EXISTS(SELECT FROM tenants WHERE tenant_id=b.tenant_id AND (stopped OR policy_epoch<>b.policy_epoch))
  OR NOT EXISTS(SELECT FROM policy_versions WHERE tenant_id=b.tenant_id AND epoch=b.policy_epoch AND body->>'evaluation'='true')
  THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF clock_timestamp()>=r.deadline THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND revision=b.contract_revision)
  OR c->'evaluation'->'binding' IS DISTINCT FROM b.body->'context' THEN PERFORM fail('CONFIRMED_BINDING_MISMATCH'); END IF;
 IF EXISTS(SELECT FROM scopes WHERE tenant_id=b.tenant_id AND scope_id IN(SELECT scope_id FROM ancestor_ids(b.tenant_id,b.scope_id)) AND revoked_at IS NOT NULL)
  OR NOT EXISTS(SELECT FROM memberships WHERE tenant_id=b.tenant_id AND principal_id=r.owner_id AND principal_kind='HUMAN' AND revoked_at IS NULL AND entitlement->>'evaluation'='true')
  THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF approved THEN
  SELECT * INTO a FROM bundle_approvals WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
  IF NOT FOUND OR a.digest<>b.digest THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
  IF clock_timestamp()>=a.expires_at THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
  IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=b.tenant_id AND principal_id=a.actor_id AND principal_kind='HUMAN'
   AND role IN('owner','admin','reviewer') AND revision=a.entitlement_revision AND revoked_at IS NULL AND entitlement->>'evaluation'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
 END IF;
END$$;

CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b execution_bundles;BEGIN
 PERFORM gate(); SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=id;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF NOT can_read_root(b.root_id) THEN PERFORM fail('POLICY_DENIED'); END IF;
 RETURN jsonb_build_object('bundle',to_jsonb(b),
 'approval',(SELECT to_jsonb(a) FROM bundle_approvals a WHERE tenant_id=b.tenant_id AND bundle_id=id),
 'root',(SELECT to_jsonb(r) FROM roots r WHERE tenant_id=b.tenant_id AND root_id=b.root_id),
 'processing',(SELECT to_jsonb(p) FROM bundle_processing p WHERE tenant_id=b.tenant_id AND bundle_id=id),
 'operations',(SELECT coalesce(jsonb_agg(to_jsonb(o)||jsonb_build_object('effect_role',e.role) ORDER BY e.ordinal),'[]') FROM bundle_effects e JOIN operations o USING(tenant_id,operation_id) WHERE e.tenant_id=b.tenant_id AND e.bundle_id=id),
 'budgets',(SELECT jsonb_agg(to_jsonb(q) ORDER BY q.scope_id,q.dimension) FROM budgets q WHERE q.tenant_id=b.tenant_id AND q.scope_id IN(SELECT scope_id FROM ancestor_ids(b.tenant_id,b.scope_id))),
 'observations',(SELECT coalesce(jsonb_agg(to_jsonb(v) ORDER BY observed_at),'[]') FROM bundle_observations v WHERE tenant_id=b.tenant_id AND bundle_id=id));
END$$;

CREATE FUNCTION bundle_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); actor uuid:=current_principal(); m memberships; b execution_bundles;
 r roots; o operations; e bundle_effects; processing_ bundle_processing; prior bundle_observations;
 old command_dedup; h text; response jsonb; x jsonb; n integer:=0; id uuid; body_ jsonb;
 outcome_ operation_state; state_ text; provider_ text; seq_ bigint; req jsonb; fresh_ boolean:=false;
BEGIN
 m:=gate();
 IF route_ IN('prepare','admit','record','observe','recover','observation_admit') THEN PERFORM bundle_broker();
 ELSIF NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p) IS DISTINCT FROM 'object' OR octet_length(p::text)>2097152 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('bundle-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'bundle.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='bundle.'||route_ AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  IF route_='admit' THEN RETURN jsonb_build_object('fresh',false,'operation',(SELECT to_jsonb(o_) FROM operations o_ WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid)); END IF;
  IF route_='observation_admit' THEN RETURN jsonb_build_object('admitted',false); END IF;
  RETURN old.response_reference;
 END IF;
 IF route_='prepare' THEN
  SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=(p->>'root_id')::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,r.root_id,(p->>'scope_id')::uuid);
  IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r.root_id) THEN PERFORM fail('BUNDLE_ALREADY_PREPARED'); END IF;
  body_:=p->'body';
  IF body_->>'schema_version' IS DISTINCT FROM 'steerarco.exact_bundle/2' OR body_->>'profile' IS DISTINCT FROM 'SIMULATOR'
   OR jsonb_typeof(body_->'effects') IS DISTINCT FROM 'array' OR jsonb_array_length(body_->'effects') NOT BETWEEN 1 AND 2
   OR p->>'digest' IS DISTINCT FROM kernel_semantic_digest('exact-bundle',body_) THEN PERFORM fail('INVALID_BUNDLE'); END IF;
  INSERT INTO execution_bundles VALUES(t,r.root_id,(p->>'scope_id')::uuid,(p->>'bundle_id')::uuid,p->>'digest',body_,r.current_revision,
   (SELECT policy_epoch FROM tenants WHERE tenant_id=t),p->>'challenge_digest',least(clock_timestamp()+interval '15 minutes',r.deadline)) RETURNING * INTO b;
  PERFORM bundle_gate(b,false);
  FOR x IN SELECT value FROM jsonb_array_elements(body_->'effects') LOOP
   id:=(x->>'operation_id')::uuid; req:=x->'request';
   IF x->>'role' IS DISTINCT FROM (CASE WHEN n=0 THEN 'refund' ELSE 'notice' END)
    OR x->>'dimension' IS DISTINCT FROM (CASE WHEN n=0 THEN 'write_ops' ELSE 'send_ops' END)
    OR x->>'request_digest' IS DISTINCT FROM kernel_semantic_digest('exact-request',req)
    OR req->>'method' IS DISTINCT FROM 'POST' OR req->>'qualification' IS DISTINCT FROM 'SIMULATOR'
    OR req->>'environment' IS DISTINCT FROM b.body->'context'->>'environment'
    OR NOT EXISTS(SELECT FROM dependency_resources WHERE tenant_id=t AND resource_id=(x->>'payload_resource_id')::uuid
     AND state='LIVE' AND verified_at IS NOT NULL AND digest=x->>'payload_sha256' AND byte_length=quantity(x->>'request_bytes')) THEN PERFORM fail('REQUEST_BINDING_MISMATCH'); END IF;
   INSERT INTO effect_slots VALUES(t,r.root_id,'bundle-'||n,1);
   INSERT INTO operations(tenant_id,root_id,scope_id,operation_id,mode,slot_name,generation,node_id,action_digest,contract_revision,plan_revision,policy_epoch,request_digest,binding_digest,payload_resource_id,adapter_config_digest,provider_key,state,retry_until,binding,manifest,request_bytes,requested_by)
   VALUES(t,r.root_id,b.scope_id,id,'FORWARD','bundle-'||n,1,id,x->>'adapter_digest',r.current_revision,1,b.policy_epoch,x->>'request_digest',b.digest,
    (x->>'payload_resource_id')::uuid,x->>'adapter_digest',req->>'idempotency_key','PROPOSED',r.deadline,
    jsonb_build_object('bundle_id',b.bundle_id,'bundle_digest',b.digest),x,quantity(x->>'request_bytes'),r.owner_id);
   INSERT INTO bundle_effects VALUES(t,b.bundle_id,id,n,x->>'role',x->>'dimension');
   INSERT INTO dependency_pins
    SELECT t,gen_random_uuid(),resource_id,id,NULL,true FROM (
     SELECT (x->>'payload_resource_id')::uuid AS resource_id
     UNION SELECT dependency_id FROM resource_dependencies WHERE tenant_id=t AND resource_id=(x->>'payload_resource_id')::uuid
    ) closure ORDER BY resource_id;
   n:=n+1;
  END LOOP;
  INSERT INTO bundle_processing VALUES(t,b.bundle_id,NULL,'UNOBSERVED',0,false);
  PERFORM append_event(t,b.root_id,'bundle.prepared',jsonb_build_object('bundle_id',b.bundle_id,'digest',b.digest));
 ELSE
  SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,b.root_id,b.scope_id);
  SELECT * INTO r FROM roots WHERE tenant_id=t AND root_id=b.root_id;
  IF NOT can_read_root(b.root_id) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF route_='approve' THEN
   IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin','reviewer') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true'
    OR (r.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
   PERFORM bundle_gate(b,false);
   IF p->>'digest' IS DISTINCT FROM b.digest OR p->>'challenge_digest' IS DISTINCT FROM b.challenge_digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   IF clock_timestamp()>=b.review_until THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
   INSERT INTO bundle_approvals VALUES(t,b.bundle_id,actor,m.revision,b.digest,clock_timestamp(),r.deadline);
   PERFORM append_event(t,b.root_id,'bundle.approved',jsonb_build_object('bundle_id',b.bundle_id,'digest',b.digest,'actor_id',actor));
  ELSIF route_='reserve' THEN
   IF m.principal_kind NOT IN('HUMAN','AGENT') OR m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
   PERFORM bundle_gate(b);
   -- All effects in the selected branch are reserved in one ranked transaction.
   FOR e IN SELECT * FROM bundle_effects WHERE tenant_id=t AND bundle_id=b.bundle_id ORDER BY ordinal LOOP
    SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=e.operation_id FOR UPDATE;
    IF o.state='PROPOSED' THEN
     PERFORM ledger_hold(t,b.root_id,b.scope_id,o.operation_id,NULL,e.dimension,1);
     UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=o.operation_id;
    ELSIF o.state<>'RESERVED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   END LOOP;
   PERFORM append_event(t,b.root_id,'bundle.reserved',jsonb_build_object('bundle_id',b.bundle_id));
  ELSIF route_ IN('admit','record','recover','observation_admit') THEN
   SELECT * INTO e FROM bundle_effects WHERE tenant_id=t AND bundle_id=b.bundle_id AND operation_id=(p->>'operation_id')::uuid;
   IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=e.operation_id FOR UPDATE;
   SELECT * INTO processing_ FROM bundle_processing WHERE tenant_id=t AND bundle_id=b.bundle_id FOR UPDATE;
   IF route_='admit' THEN
    PERFORM bundle_gate(b);
    IF o.state<>'RESERVED' OR o.attempt_count<>0 THEN PERFORM fail('INVOCATION_CONSUMED'); END IF;
    IF p->>'request_digest' IS DISTINCT FROM o.request_digest THEN PERFORM fail('REQUEST_BINDING_MISMATCH'); END IF;
    IF e.ordinal>0 AND (processing_.state<>'ISSUED' OR processing_.incident OR EXISTS(SELECT FROM operations o2 JOIN bundle_effects e2 USING(tenant_id,operation_id) WHERE e2.tenant_id=t AND e2.bundle_id=b.bundle_id AND e2.ordinal<e.ordinal AND o2.state<>'SUCCEEDED')) THEN PERFORM fail('ISSUANCE_REQUIRED'); END IF;
    IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=b.root_id AND operation_id<>o.operation_id AND state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
    PERFORM ledger_charge(t,b.scope_id,'attempt_calls',1);
    PERFORM ledger_charge(t,b.scope_id,'app_egress_bytes',o.request_bytes);
    UPDATE operations SET state='DISPATCH_COMMITTED',dispatch_committed_at=clock_timestamp() WHERE tenant_id=t AND operation_id=o.operation_id;
    UPDATE operations SET state='ATTEMPT_STARTED',attempt_count=1,fence=fence+1,first_attempt_at=clock_timestamp(),lease_owner=(p->>'worker_id')::uuid,lease_expires_at=clock_timestamp()+interval '30 seconds' WHERE tenant_id=t AND operation_id=o.operation_id RETURNING * INTO o;
    INSERT INTO attempts VALUES(t,o.operation_id,1,o.fence,o.request_digest,clock_timestamp(),NULL,o.request_bytes,'STARTED');
    UPDATE roots SET lifecycle='RUNNING' WHERE tenant_id=t AND root_id=b.root_id;
    PERFORM append_event(t,b.root_id,'bundle.attempt_started',jsonb_build_object('operation_id',o.operation_id));
    fresh_:=true;
   ELSIF route_='observation_admit' THEN
    IF e.role<>'refund' OR o.attempt_count<>1 THEN PERFORM fail('OBSERVATION_DENIED'); END IF;
    IF (SELECT count(*) FROM events WHERE tenant_id=t AND root_id=b.root_id AND kind='bundle.observation_admitted')>=8 THEN PERFORM fail('OBSERVATION_LIMIT'); END IF;
    PERFORM ledger_charge(t,b.scope_id,'read_calls',1);
    PERFORM ledger_charge(t,b.scope_id,'attempt_calls',1);
    PERFORM append_event(t,b.root_id,'bundle.observation_admitted',jsonb_build_object('operation_id',o.operation_id));
   ELSIF route_='recover' THEN
    IF o.state<>'ATTEMPT_STARTED' OR o.lease_expires_at>=clock_timestamp() THEN PERFORM fail('LEASE_ACTIVE'); END IF;
    UPDATE operations SET state='OUTCOME_UNKNOWN',fence=fence+1 WHERE tenant_id=t AND operation_id=o.operation_id RETURNING * INTO o;
    UPDATE attempts SET outcome='UNKNOWN',ended_at=clock_timestamp() WHERE tenant_id=t AND operation_id=o.operation_id AND number=1;
   ELSE
    IF o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN') OR quantity(p->>'fence')<>o.fence THEN PERFORM fail('LEASE_FENCED'); END IF;
    state_:=p->>'outcome'; provider_:=p->>'provider_id';
    IF state_ NOT IN('DONE','NO_EFFECT','UNKNOWN') OR (state_='DONE' AND (provider_ IS NULL OR provider_='')) THEN PERFORM fail('INVALID_SCHEMA'); END IF;
    outcome_:=CASE state_ WHEN 'DONE' THEN 'SUCCEEDED'::operation_state WHEN 'NO_EFFECT' THEN 'FAILED_NO_EFFECT'::operation_state ELSE 'OUTCOME_UNKNOWN'::operation_state END;
    UPDATE operations SET state=outcome_ WHERE tenant_id=t AND operation_id=o.operation_id RETURNING * INTO o;
    UPDATE attempts SET outcome=CASE state_ WHEN 'DONE' THEN 'ACCEPTED' ELSE state_ END,ended_at=clock_timestamp() WHERE tenant_id=t AND operation_id=o.operation_id AND number=1;
    INSERT INTO receipts VALUES(t,gen_random_uuid(),o.operation_id,1,CASE state_ WHEN 'DONE' THEN 'ACCEPTED' WHEN 'NO_EFFECT' THEN 'PROVEN_NO_EFFECT' ELSE 'UNKNOWN' END,provider_,p->'evidence',kernel_semantic_digest('bundle-receipt',p->'evidence'));
    IF state_<>'UNKNOWN' THEN PERFORM ledger_settle(t,o.operation_id,NULL,state_='DONE'); END IF;
    IF e.role='refund' AND state_='DONE' THEN UPDATE bundle_processing SET provider_id=provider_ WHERE tenant_id=t AND bundle_id=b.bundle_id; END IF;
    IF e.role='refund' AND state_='NO_EFFECT' THEN
     FOR x IN SELECT to_jsonb(o2) FROM operations o2 JOIN bundle_effects e2 USING(tenant_id,operation_id) WHERE e2.tenant_id=t AND e2.bundle_id=b.bundle_id AND e2.ordinal>0 AND o2.attempt_count=0 LOOP
      PERFORM ledger_settle(t,(x->>'operation_id')::uuid,NULL,false);
      UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=(x->>'operation_id')::uuid;
     END LOOP;
    END IF;
    PERFORM append_event(t,b.root_id,'bundle.effect_observed',jsonb_build_object('operation_id',o.operation_id,'outcome',state_));
   END IF;
  ELSIF route_='observe' THEN
   SELECT * INTO processing_ FROM bundle_processing WHERE tenant_id=t AND bundle_id=b.bundle_id FOR UPDATE;
   SELECT o2.* INTO o FROM operations o2 JOIN bundle_effects e2 USING(tenant_id,operation_id) WHERE e2.tenant_id=t AND e2.bundle_id=b.bundle_id AND e2.role='refund';
   body_:=p->'observation';
   IF o.state<>'SUCCEEDED' OR body_->>'operation_id' IS DISTINCT FROM o.operation_id::text
    OR body_->>'provider_id' IS DISTINCT FROM processing_.provider_id
    OR body_->'binding' IS DISTINCT FROM b.body->'context'
    OR body_->>'request_digest' IS DISTINCT FROM o.request_digest THEN PERFORM fail('OBSERVATION_BINDING_MISMATCH'); END IF;
   SELECT * INTO prior FROM bundle_observations WHERE tenant_id=t AND bundle_id=b.bundle_id AND event_id=body_->>'event_id';
   IF FOUND THEN
    IF prior.digest<>kernel_semantic_digest('bundle-observation',body_) THEN
     UPDATE bundle_processing SET incident=true WHERE tenant_id=t AND bundle_id=b.bundle_id;
     PERFORM append_event(t,b.root_id,'bundle.receipt_conflict',body_);
    END IF;
   ELSE
    state_:=body_->>'state'; seq_:=quantity(body_->>'sequence');
    IF state_ NOT IN('PENDING','ISSUED','FAILED','UNKNOWN') OR seq_<=processing_.observation_sequence THEN PERFORM fail('STALE_OBSERVATION'); END IF;
    IF processing_.state='FAILED' OR (processing_.state='ISSUED' AND state_ IN('PENDING','UNKNOWN')) THEN PERFORM fail('OBSERVATION_CONFLICT'); END IF;
    INSERT INTO bundle_observations(tenant_id,bundle_id,event_id,operation_id,digest,body) VALUES(t,b.bundle_id,body_->>'event_id',o.operation_id,kernel_semantic_digest('bundle-observation',body_),body_);
    UPDATE bundle_processing SET state=state_,observation_sequence=seq_,incident=incident OR (processing_.state='ISSUED' AND state_='FAILED') WHERE tenant_id=t AND bundle_id=b.bundle_id;
    IF state_='FAILED' THEN
     FOR x IN SELECT to_jsonb(o2) FROM operations o2 JOIN bundle_effects e2 USING(tenant_id,operation_id) WHERE e2.tenant_id=t AND e2.bundle_id=b.bundle_id AND e2.ordinal>0 AND o2.attempt_count=0 AND o2.state IN('PROPOSED','RESERVED') LOOP
      PERFORM ledger_settle(t,(x->>'operation_id')::uuid,NULL,false);
      UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=(x->>'operation_id')::uuid;
     END LOOP;
    END IF;
    PERFORM append_event(t,b.root_id,'bundle.processing_observed',body_);
   END IF;
  ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 END IF;
 response:=CASE WHEN route_='admit' THEN to_jsonb(o) WHEN route_='observation_admit' THEN jsonb_build_object('admitted',true) ELSE bundle_snapshot(b.bundle_id) END;
 -- The durable command receipt never contains freshness/permission.
 INSERT INTO command_dedup VALUES(t,actor,'bundle.'||route_,key_,h,response);
 IF route_='admit' THEN RETURN jsonb_build_object('fresh',fresh_,'operation',response); END IF;
 RETURN response;
END$$;

-- Old generic SQL entries cannot approve/admit/settle new-profile operations.
ALTER FUNCTION kernel_command(text,text,jsonb) RENAME TO kernel_command_pre_bundles;
REVOKE ALL ON FUNCTION kernel_command_pre_bundles(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
CREATE FUNCTION kernel_command(route text,command_key text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF p ? 'operation_id' AND EXISTS(SELECT FROM bundle_effects WHERE tenant_id=current_tenant() AND operation_id=(p->>'operation_id')::uuid) THEN PERFORM fail('BUNDLE_COMMAND_REQUIRED'); END IF;
 RETURN kernel_command_pre_bundles(route,command_key,p);
END$$;
REVOKE ALL ON FUNCTION bundle_broker(),bundle_gate(execution_bundles,boolean),bundle_snapshot(uuid),bundle_command(text,text,jsonb),kernel_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kernel_command(text,text,jsonb) TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
GRANT EXECUTE ON FUNCTION bundle_snapshot(uuid),bundle_command(text,text,jsonb) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('025_exact_bundles',now());
COMMIT;
