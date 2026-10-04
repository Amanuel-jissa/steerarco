-- Approved packages and untrusted agent proposals extend the existing root ledger.
-- No old migrations or authority procedures are replaced by this migration.
BEGIN;
SET search_path=steerarco,pg_catalog,pg_temp;
CREATE TABLE approved_domain_packages (
 tenant_id uuid NOT NULL REFERENCES tenants,digest digest256 NOT NULL,
 name text NOT NULL,version text NOT NULL,manifest jsonb NOT NULL,
 installed_by uuid NOT NULL,installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 enabled boolean NOT NULL DEFAULT true,revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 PRIMARY KEY(tenant_id,digest),UNIQUE(tenant_id,name,version));
CREATE TABLE agent_task_proposals (
 tenant_id uuid NOT NULL,proposal_id uuid NOT NULL,proposer_id uuid NOT NULL,
 package_digest digest256 NOT NULL,envelope jsonb NOT NULL,envelope_digest digest256 NOT NULL,
 payload_digest digest256 NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,proposal_id),FOREIGN KEY(tenant_id,package_digest) REFERENCES approved_domain_packages);
CREATE TABLE agent_task_bindings (
 tenant_id uuid NOT NULL,proposal_id uuid NOT NULL,root_id uuid NOT NULL,
 package_digest digest256 NOT NULL,payload_digest digest256 NOT NULL,
 contract_digest digest256 NOT NULL,envelope_digest digest256 NOT NULL,accepted_by uuid NOT NULL,
 max_segments bigint NOT NULL CHECK(max_segments BETWEEN 1 AND 32),
 accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,root_id),UNIQUE(tenant_id,proposal_id),
 FOREIGN KEY(tenant_id,proposal_id) REFERENCES agent_task_proposals,
 FOREIGN KEY(tenant_id,root_id) REFERENCES roots,
 FOREIGN KEY(tenant_id,package_digest) REFERENCES approved_domain_packages);
CREATE TABLE agent_segments (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,segment_id uuid NOT NULL,
 sequence bigint NOT NULL CHECK(sequence>0),proposed_by uuid NOT NULL,
 proposal jsonb NOT NULL,digest digest256 NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,segment_id),UNIQUE(tenant_id,root_id,sequence),
 FOREIGN KEY(tenant_id,root_id) REFERENCES agent_task_bindings);
CREATE TABLE agent_model_requests (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,request_id uuid NOT NULL,
 scope_id uuid NOT NULL,principal_id uuid NOT NULL,request_digest digest256 NOT NULL,
 request_bytes bigint NOT NULL CHECK(request_bytes BETWEEN 1 AND 1048576),
 output_max_bytes bigint NOT NULL CHECK(output_max_bytes BETWEEN 1 AND 1048576),
 model text NOT NULL,endpoint text NOT NULL,admitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,request_id),FOREIGN KEY(tenant_id,root_id) REFERENCES agent_task_bindings,
 FOREIGN KEY(tenant_id,root_id,scope_id) REFERENCES scopes(tenant_id,root_id,scope_id));

CREATE FUNCTION package_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-ARRAY['enabled','revision']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['enabled','revision']) THEN PERFORM fail('IMMUTABLE_RECORD'); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER package_immutable BEFORE UPDATE OR DELETE ON approved_domain_packages FOR EACH ROW EXECUTE FUNCTION package_immutable();
DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['agent_task_proposals','agent_task_bindings','agent_segments','agent_model_requests'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n);
END LOOP;END$$;

-- Holds the package lock until the actual effect transaction commits. Revocation
-- only locks this row, so it cannot invert the existing root/ledger lock order.
CREATE FUNCTION require_active_package(t uuid,r uuid) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE pkg approved_domain_packages;binding_ agent_task_bindings;BEGIN
 SELECT * INTO binding_ FROM agent_task_bindings WHERE tenant_id=t AND root_id=r;
 IF NOT FOUND THEN RETURN; END IF; -- Unmodified Phase 1 roots retain their meaning.
 SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=binding_.package_digest FOR SHARE;
 IF NOT FOUND OR NOT pkg.enabled THEN PERFORM fail('PACKAGE_DISABLED'); END IF;
END$$;
CREATE FUNCTION guard_package_operation() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF NEW.mode='FORWARD' AND (TG_OP='INSERT' OR NEW.state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED')) THEN PERFORM require_active_package(NEW.tenant_id,NEW.root_id); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER approved_package_operation BEFORE INSERT OR UPDATE OF state ON operations FOR EACH ROW EXECUTE FUNCTION guard_package_operation();
CREATE FUNCTION guard_package_version() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE op operations;BEGIN
 IF NEW.operation_id IS NOT NULL THEN
  SELECT * INTO op FROM operations WHERE tenant_id=NEW.tenant_id AND operation_id=NEW.operation_id;
  IF op.mode='FORWARD' THEN PERFORM require_active_package(NEW.tenant_id,op.root_id); END IF;
 END IF;RETURN NEW;
END$$;
CREATE TRIGGER approved_package_version BEFORE INSERT ON versions FOR EACH ROW EXECUTE FUNCTION guard_package_version();

-- Guard preparation/initialization too, while preserving the exact Phase 1
-- recovery authority implementation and its restoration exception.
ALTER FUNCTION recovery_authority(uuid,uuid,uuid,uuid,text,boolean) RENAME TO recovery_authority_phase1;
CREATE FUNCTION recovery_authority(t uuid,r uuid,s uuid,doc uuid,action text,is_restore boolean DEFAULT false) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM recovery_authority_phase1(t,r,s,doc,action,is_restore);
 IF NOT is_restore THEN PERFORM require_active_package(t,r); END IF;
END$$;
REVOKE ALL ON FUNCTION recovery_authority(uuid,uuid,uuid,uuid,text,boolean) FROM PUBLIC;

-- Resolve only an existing current scope: an agent cannot choose a new root or
-- mint a scope while continuing. Every budget debit uses the original ancestors.
CREATE FUNCTION agent_active_scope(t uuid,r uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE s uuid;root_ roots;BEGIN
 PERFORM gate();
 IF t<>current_tenant() OR NOT can_read_root(r) THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT sc.scope_id INTO s FROM scopes sc WHERE sc.tenant_id=t AND sc.root_id=r AND sc.principal_id=current_principal() AND sc.revoked_at IS NULL ORDER BY sc.depth,sc.scope_id LIMIT 1;
 IF s IS NULL THEN PERFORM fail('SCOPE_DENIED'); END IF;
 PERFORM lock_chain(t,r,s);
 IF NOT (SELECT scope_body FROM scopes WHERE tenant_id=t AND scope_id=s) @> (SELECT body->'scope' FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r)) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=r;
 IF root_.deadline<=clock_timestamp() OR root_.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR root_.outcome<>'UNDECIDED' OR EXISTS(SELECT FROM tenants WHERE tenant_id=t AND stopped) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id IN(SELECT scope_id FROM ancestor_ids(t,s)) AND revoked_at IS NOT NULL) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF NOT EXISTS(SELECT FROM agent_task_bindings WHERE tenant_id=t AND root_id=r) THEN PERFORM fail('NOT_FOUND'); END IF;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF (SELECT contract_digest FROM agent_task_bindings WHERE tenant_id=t AND root_id=r) IS DISTINCT FROM (SELECT digest FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision) THEN PERFORM fail('VERSION_CHANGED'); END IF;
 PERFORM require_active_package(t,r);RETURN s;
END$$;

CREATE FUNCTION package_registry_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;old command_dedup;
 hash_ text;namespace_ text:='package.'||route_;response jsonb;pkg approved_domain_packages;
 proposal_ agent_task_proposals;binding_ agent_task_bindings;r uuid;s uuid;id uuid;seq bigint;cap bigint;body_ jsonb;policy_ jsonb;digest_ text;contract_ contract_revisions;root_ roots;
BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role='viewer' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' OR octet_length(p::text)>262144 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 hash_:=kernel_semantic_digest('package-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||namespace_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route=namespace_ AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>hash_ THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  -- Lost admission responses cannot authorize a second provider dispatch.
  IF route_='model_charge' THEN RETURN old.response_reference||jsonb_build_object('admitted',false,'state','ALREADY_ADMITTED'); END IF;
  IF route_='observe' THEN PERFORM agent_active_scope(t,(p->>'root_id')::uuid); END IF;
  RETURN old.response_reference;
 END IF;
 IF route_ IN('install','enable','revoke') THEN
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF route_='install' THEN
   body_:=p->'manifest';digest_:=kernel_semantic_digest('domain-package',body_);
   IF body_->>'schema_version' IS DISTINCT FROM 'steerarco.domain_package/1' OR body_->>'name' IS NULL OR body_->>'version' IS NULL OR p->>'digest' IS DISTINCT FROM digest_ THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   PERFORM pg_advisory_xact_lock(hashtextextended(t::text||(body_->>'name')||':'||(body_->>'version'),0));
   SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND name=body_->>'name' AND version=body_->>'version' FOR UPDATE;
   IF FOUND THEN
    IF pkg.digest<>digest_ OR pkg.manifest<>body_ THEN PERFORM fail('PACKAGE_VERSION_CONFLICT'); END IF;
   ELSE INSERT INTO approved_domain_packages(tenant_id,digest,name,version,manifest,installed_by) VALUES(t,digest_,body_->>'name',body_->>'version',body_,actor) RETURNING * INTO pkg;END IF;
  ELSE
   SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=p->>'digest' FOR UPDATE;
   IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
   UPDATE approved_domain_packages SET enabled=(route_='enable'),revision=revision+1 WHERE tenant_id=t AND digest=pkg.digest RETURNING * INTO pkg;
  END IF;
  response:=to_jsonb(pkg)||jsonb_build_object('revision',pkg.revision::text);
 ELSIF route_='propose' THEN
  IF m.principal_kind NOT IN('AGENT','HUMAN') OR m.role NOT IN('agent','owner','admin','reviewer') THEN PERFORM fail('POLICY_DENIED'); END IF;
  body_:=p->'envelope';
  IF body_->>'schema_version' IS DISTINCT FROM 'steerarco.task_envelope/1' OR jsonb_typeof(body_->'payload') IS DISTINCT FROM 'object' OR (body_-ARRAY['schema_version','package','payload','model_policy'])<>'{}'::jsonb THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=body_->'package'->>'digest' FOR SHARE;
  IF NOT FOUND OR pkg.name IS DISTINCT FROM body_->'package'->>'name' OR pkg.version IS DISTINCT FROM body_->'package'->>'version' THEN PERFORM fail('PACKAGE_NOT_INSTALLED'); END IF;
  IF NOT pkg.enabled THEN PERFORM fail('PACKAGE_DISABLED'); END IF;
  -- Avoid unlimited durable storage from an unconfirmed autonomous loop.
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'task-proposals',0));
  IF (SELECT count(*) FROM agent_task_proposals q WHERE q.tenant_id=t AND q.proposer_id=actor AND NOT EXISTS(SELECT FROM agent_task_bindings b WHERE b.tenant_id=t AND b.proposal_id=q.proposal_id))>=32 THEN PERFORM fail('PROPOSAL_LIMIT'); END IF;
  id:=gen_random_uuid();
  INSERT INTO agent_task_proposals VALUES(t,id,actor,pkg.digest,body_,kernel_semantic_digest('task-envelope',body_),kernel_semantic_digest('domain-payload',body_->'payload'),clock_timestamp()) RETURNING * INTO proposal_;
  response:=to_jsonb(proposal_)||jsonb_build_object('state','WAITING_REVIEW');
 ELSIF route_='bind' THEN
  IF m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
  SELECT * INTO proposal_ FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=(p->>'proposal_id')::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  r:=(p->>'root_id')::uuid;SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=r;
  IF NOT FOUND OR (root_.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
  PERFORM lock_chain(t,r,root_.root_scope_id);
  SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=r;
  IF root_.lifecycle NOT IN('DRAFT','CONFIRMED') OR EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r) THEN PERFORM fail('TASK_ALREADY_STARTED'); END IF;
  SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=proposal_.package_digest FOR SHARE;
  IF NOT pkg.enabled THEN PERFORM fail('PACKAGE_DISABLED'); END IF;
  SELECT * INTO contract_ FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision;
  IF p->>'contract_digest' IS DISTINCT FROM contract_.digest THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
  -- The initial segment is not a continuation; all later segments consume
  -- the confirmed max_continuations bound even across agents/replans.
  cap:=least(32,quantity(coalesce(p->>'max_segments','16')),quantity(contract_.body->'limits'->>'max_nodes'),1+quantity(contract_.body->'limits'->>'max_continuations'));
  policy_:=proposal_.envelope->'model_policy';
  IF policy_ IS NOT NULL AND policy_<>'null'::jsonb AND (jsonb_typeof(policy_)<>'object' OR normalize_semantic(policy_)->'source_fields' IS DISTINCT FROM normalize_semantic(contract_.body->'scope')->'source_fields') THEN PERFORM fail('MODEL_DISCLOSURE_SCOPE_MISMATCH'); END IF;
  INSERT INTO agent_task_bindings(tenant_id,proposal_id,root_id,package_digest,payload_digest,contract_digest,envelope_digest,accepted_by,max_segments) VALUES(t,proposal_.proposal_id,r,pkg.digest,proposal_.payload_digest,contract_.digest,proposal_.envelope_digest,actor,cap) RETURNING * INTO binding_;
  PERFORM append_event(t,r,'agent.task_bound',jsonb_build_object('proposal_id',proposal_.proposal_id,'package_digest',pkg.digest,'payload_digest',proposal_.payload_digest,'envelope_digest',proposal_.envelope_digest));
  response:=to_jsonb(binding_)||jsonb_build_object('max_segments',cap::text);
 ELSIF route_ IN('continue','model_charge','observe') THEN
  r:=(p->>'root_id')::uuid;s:=agent_active_scope(t,r);
  SELECT * INTO binding_ FROM agent_task_bindings WHERE tenant_id=t AND root_id=r;
  IF route_='observe' THEN
   PERFORM ledger_charge(t,s,'read_calls',1);
   PERFORM append_event(t,r,'agent.observation_permitted',jsonb_build_object('scope_id',s));
   response:=jsonb_build_object('root_id',r,'scope_id',s,'charged_read_calls','1');
  ELSIF route_='continue' THEN
   body_:=p->'proposal';
   IF jsonb_typeof(body_) IS DISTINCT FROM 'object' OR octet_length(body_::text)>65536 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   SELECT count(*)+1 INTO seq FROM agent_segments WHERE tenant_id=t AND root_id=r;
   IF seq>binding_.max_segments THEN PERFORM fail('CONTINUATION_LIMIT'); END IF;
   id:=gen_random_uuid();digest_:=kernel_semantic_digest('agent-segment',body_);
   INSERT INTO agent_segments VALUES(t,r,id,seq,actor,body_,digest_,clock_timestamp());
   PERFORM append_event(t,r,'agent.segment_proposed',jsonb_build_object('segment_id',id,'digest',digest_,'sequence',seq::text));
   response:=jsonb_build_object('root_id',r,'segment_id',id,'sequence',seq::text,'digest',digest_,'state','PROPOSED');
  ELSE
   body_:=p->'request';
   SELECT envelope->'model_policy' INTO policy_ FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=binding_.proposal_id;
   IF policy_ IS NULL OR policy_='null'::jsonb OR body_->>'endpoint' IS DISTINCT FROM policy_->>'endpoint' OR body_->>'model' IS DISTINCT FROM policy_->>'model' OR quantity(body_->>'output_max_bytes')>quantity(policy_->>'max_output_bytes') THEN PERFORM fail('MODEL_DISCLOSURE_DENIED'); END IF;
   IF body_->>'schema_version' IS DISTINCT FROM 'steerarco.model_request/1' OR body_->>'model' IS NULL OR length(body_->>'model')>128 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   id:=gen_random_uuid();
   INSERT INTO agent_model_requests VALUES(t,r,id,s,actor,(body_->>'request_digest')::digest256,quantity(body_->>'request_bytes'),quantity(body_->>'output_max_bytes'),body_->>'model',body_->>'endpoint',clock_timestamp());
   PERFORM ledger_charge(t,s,'attempt_calls',1);
   PERFORM ledger_charge(t,s,'app_egress_bytes',quantity(body_->>'request_bytes')+quantity(body_->>'output_max_bytes'));
   PERFORM append_event(t,r,'agent.model_admitted',jsonb_build_object('request_id',id,'request_digest',body_->>'request_digest','scope_id',s));
   response:=jsonb_build_object('root_id',r,'request_id',id,'request_digest',body_->>'request_digest','admitted',true,'state','ADMITTED','charged_attempts','1','charged_bytes',(quantity(body_->>'request_bytes')+quantity(body_->>'output_max_bytes'))::text);
  END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
 INSERT INTO command_dedup VALUES(t,actor,namespace_,key_,hash_,response);RETURN response;
END$$;

CREATE FUNCTION package_registry_read(kind_ text,id_ text DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;t uuid:=current_tenant();result jsonb;r uuid;s uuid;proposal_ agent_task_proposals;binding_ agent_task_bindings;BEGIN
 m:=gate();
 IF kind_='packages' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('revision',x.revision::text)),'[]') INTO result FROM(SELECT * FROM approved_domain_packages WHERE tenant_id=t ORDER BY name,version LIMIT 100) x;
 ELSIF kind_='package' THEN
  SELECT to_jsonb(x)||jsonb_build_object('revision',x.revision::text) INTO result FROM approved_domain_packages x WHERE tenant_id=t AND digest=id_;
 ELSIF kind_ IN('proposal','task','active') THEN
  IF kind_='proposal' THEN SELECT * INTO proposal_ FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=id_::uuid;
  ELSE SELECT * INTO binding_ FROM agent_task_bindings WHERE tenant_id=t AND root_id=id_::uuid;SELECT * INTO proposal_ FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=binding_.proposal_id;END IF;
  IF proposal_.proposal_id IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
  IF proposal_.proposer_id<>current_principal() AND NOT (m.principal_kind='HUMAN' AND m.role IN('owner','admin')) THEN PERFORM fail('POLICY_DENIED'); END IF;
  SELECT * INTO binding_ FROM agent_task_bindings WHERE tenant_id=t AND proposal_id=proposal_.proposal_id;
  IF binding_.root_id IS NOT NULL AND kind_<>'active' THEN
   PERFORM 1 FROM roots WHERE tenant_id=t AND root_id=binding_.root_id FOR SHARE;
   IF NOT can_read_root(binding_.root_id) THEN PERFORM fail('POLICY_DENIED'); END IF;
   PERFORM 1 FROM scopes WHERE tenant_id=t AND root_id=binding_.root_id ORDER BY scope_id FOR SHARE;
   IF m.role<>'admin' AND NOT EXISTS(SELECT FROM scopes sc WHERE sc.tenant_id=t AND sc.root_id=binding_.root_id AND sc.principal_id=current_principal() AND sc.revoked_at IS NULL AND sc.scope_body @> (SELECT body->'scope' FROM contract_revisions WHERE tenant_id=t AND root_id=binding_.root_id AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=binding_.root_id)) AND NOT EXISTS(SELECT FROM scopes ancestor WHERE ancestor.tenant_id=t AND ancestor.scope_id IN(SELECT scope_id FROM ancestor_ids(t,sc.scope_id)) AND ancestor.revoked_at IS NOT NULL)) THEN PERFORM fail('SCOPE_DENIED'); END IF;
  END IF;
  IF kind_='active' THEN s:=agent_active_scope(t,binding_.root_id); END IF;
  result:=to_jsonb(proposal_)||jsonb_build_object('state',CASE WHEN binding_.root_id IS NULL THEN 'WAITING_REVIEW' ELSE 'BOUND' END,'binding',CASE WHEN binding_.root_id IS NULL THEN NULL ELSE to_jsonb(binding_)||jsonb_build_object('max_segments',binding_.max_segments::text) END);
  IF binding_.root_id IS NOT NULL THEN
   result:=result||jsonb_build_object('root_id',binding_.root_id,'scope_id',s,'segments',(SELECT count(*)::text FROM agent_segments WHERE tenant_id=t AND root_id=binding_.root_id),'segment_proposals',(SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('sequence',x.sequence::text) ORDER BY x.sequence),'[]') FROM agent_segments x WHERE x.tenant_id=t AND x.root_id=binding_.root_id));
  END IF;
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
 IF result IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;RETURN result;
END$$;

DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['approved_domain_packages','agent_task_proposals','agent_task_bindings','agent_segments','agent_model_requests'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=current_tenant()) WITH CHECK (tenant_id=current_tenant())',n);
 EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
END LOOP;END$$;
REVOKE ALL ON FUNCTION package_immutable(),require_active_package(uuid,uuid),guard_package_operation(),guard_package_version(),agent_active_scope(uuid,uuid),package_registry_command(text,text,jsonb),package_registry_read(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION package_registry_command(text,text,jsonb),package_registry_read(text,text) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('014_domain_packages');
COMMIT;
