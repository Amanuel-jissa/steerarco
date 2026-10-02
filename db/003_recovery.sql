-- Verified controlled storage and atomic recovery. Apply after 002_kernel.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE resource_dependencies (
 tenant_id uuid NOT NULL,resource_id uuid NOT NULL,dependency_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,resource_id,dependency_id),
 FOREIGN KEY(tenant_id,resource_id) REFERENCES dependency_resources,
 FOREIGN KEY(tenant_id,dependency_id) REFERENCES dependency_resources,
 CHECK(resource_id<>dependency_id));
CREATE TABLE storage_verifications (
 tenant_id uuid NOT NULL,verification_id uuid NOT NULL DEFAULT gen_random_uuid(),
 resource_ids uuid[] NOT NULL,verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,verification_id));
CREATE TABLE storage_quotas (
 tenant_id uuid PRIMARY KEY REFERENCES tenants,approved bigint NOT NULL DEFAULT 67108864,
 allocated bigint NOT NULL DEFAULT 0,CHECK(allocated>=0 AND allocated<=approved));
CREATE TABLE deletion_jobs (
 tenant_id uuid NOT NULL,resource_id uuid NOT NULL,storage_generation uuid NOT NULL,
 fence bigint NOT NULL,completed_at timestamptz,
 PRIMARY KEY(tenant_id,resource_id,fence),FOREIGN KEY(tenant_id,resource_id) REFERENCES dependency_resources);
CREATE TABLE recovery_reviews (tenant_id uuid NOT NULL,review_id uuid NOT NULL,obligation_id uuid NOT NULL,revision bigint NOT NULL,action text NOT NULL,binding jsonb NOT NULL,binding_digest digest256 NOT NULL,actor_id uuid NOT NULL,expires_at timestamptz NOT NULL,PRIMARY KEY(tenant_id,review_id),FOREIGN KEY(tenant_id,obligation_id) REFERENCES obligations);
ALTER TABLE obligations ADD COLUMN owner_acknowledgment jsonb;
ALTER TABLE obligations ADD COLUMN review_at timestamptz;
ALTER TABLE obligations ADD COLUMN original_digest digest256;
ALTER TABLE obligations ADD COLUMN restore_operation_id uuid;
ALTER TABLE obligations ADD COLUMN restored_version_id uuid;
ALTER TABLE obligations ADD COLUMN original_label jsonb NOT NULL DEFAULT '{}';
ALTER TABLE obligations ADD COLUMN document_acl_revision bigint NOT NULL DEFAULT 1;
ALTER TABLE obligations ADD CONSTRAINT restore_operation FOREIGN KEY(tenant_id,restore_operation_id) REFERENCES operations;
ALTER TABLE obligations ADD CONSTRAINT restored_version FOREIGN KEY(tenant_id,target_document_id,restored_version_id) REFERENCES versions;

CREATE FUNCTION store_role(role_name text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ BEGIN
 IF NOT pg_has_role(session_user,role_name,'MEMBER') THEN PERFORM fail('POLICY_DENIED'); END IF;
END $$;
CREATE FUNCTION register_resources(items jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE item jsonb; dep jsonb;t uuid:=current_tenant();bytes bigint:=0; BEGIN
 PERFORM store_role('steerarco_writer');
 IF jsonb_typeof(items)<>'array' OR jsonb_array_length(items)<>4 THEN PERFORM fail('DEPENDENCY_CLOSURE_INVALID'); END IF;
 PERFORM 1 FROM tenants WHERE tenant_id=t FOR SHARE; IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 INSERT INTO storage_quotas(tenant_id) VALUES(t) ON CONFLICT DO NOTHING;
 PERFORM 1 FROM storage_quotas WHERE tenant_id=t FOR UPDATE;
 FOR item IN SELECT * FROM jsonb_array_elements(items) LOOP bytes:=bytes+quantity(item->>'byte_length')+CASE WHEN item->>'kind'='BLOB' THEN 28 ELSE 0 END; END LOOP;
 UPDATE storage_quotas SET allocated=allocated+bytes WHERE tenant_id=t AND allocated+bytes<=approved;
 IF NOT FOUND THEN PERFORM fail('STORAGE_QUOTA_EXCEEDED'); END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(items) LOOP
  IF item->>'storage_locator'<>item->>'storage_generation' THEN PERFORM fail('INVALID_STORAGE_GENERATION'); END IF;
  INSERT INTO dependency_resources(tenant_id,resource_id,kind,storage_generation,storage_locator,digest,byte_length,verified_at,retain_until)
  VALUES(t,(item->>'resource_id')::uuid,item->>'kind',(item->>'storage_generation')::uuid,item->>'storage_locator',item->>'digest',quantity(item->>'byte_length'),clock_timestamp(),clock_timestamp()+interval '10 minutes');
 END LOOP;
 FOR item IN SELECT * FROM jsonb_array_elements(items) LOOP
  FOR dep IN SELECT * FROM jsonb_array_elements(item->'dependencies') LOOP
   INSERT INTO resource_dependencies VALUES(t,(item->>'resource_id')::uuid,(dep#>>'{}')::uuid);
  END LOOP;
 END LOOP;
END $$;
CREATE FUNCTION resource_bundle(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE result jsonb; BEGIN
 PERFORM store_role('steerarco_writer');
 SELECT jsonb_agg(jsonb_build_object('resource_id',resource_id,'kind',kind,'storage_generation',storage_generation,'digest',digest,'byte_length',byte_length::text,'state',state) ORDER BY resource_id)
 INTO result FROM dependency_resources WHERE tenant_id=current_tenant() AND (resource_id=id OR resource_id IN(SELECT dependency_id FROM resource_dependencies WHERE tenant_id=current_tenant() AND resource_id=id));
 IF result IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
 RETURN result;
END $$;
CREATE FUNCTION verify_resources(ids uuid[]) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE v uuid:=gen_random_uuid();t uuid:=current_tenant();BEGIN
 PERFORM store_role('steerarco_writer');
 PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
 IF (SELECT count(*) FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) AND state='LIVE')<>cardinality(ids) THEN PERFORM fail('RESOURCE_DELETING'); END IF;
 INSERT INTO storage_verifications VALUES(t,v,ids,clock_timestamp());
 UPDATE dependency_resources SET verified_at=clock_timestamp() WHERE tenant_id=t AND resource_id=ANY(ids);
 RETURN v;
END $$;
CREATE FUNCTION verified_closure(t uuid,blob uuid,verification uuid) RETURNS uuid[] LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE ids uuid[];BEGIN
 SELECT array_agg(resource_id ORDER BY resource_id) INTO ids FROM dependency_resources
 WHERE tenant_id=t AND (resource_id=blob OR resource_id IN(SELECT dependency_id FROM resource_dependencies WHERE tenant_id=t AND resource_id=blob));
 IF cardinality(ids)<>4 OR NOT EXISTS(SELECT FROM storage_verifications WHERE tenant_id=t AND verification_id=verification AND resource_ids @> ids AND verified_at>clock_timestamp()-interval '60 seconds') THEN PERFORM fail('SNAPSHOT_NOT_VERIFIED'); END IF;
 IF EXISTS(SELECT FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) AND (state<>'LIVE' OR verified_at IS NULL)) THEN PERFORM fail('RESOURCE_DELETING'); END IF;
 RETURN ids;
END $$;
CREATE FUNCTION protect_resource() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 IF (to_jsonb(NEW)-ARRAY['state','deletion_fence','verified_at','retain_until']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','deletion_fence','verified_at','retain_until']) THEN PERFORM fail('IMMUTABLE_RECORD'); END IF;
 IF OLD.state='DELETED' AND NEW.state<>'DELETED' OR OLD.state='DELETING' AND NEW.state NOT IN('DELETING','DELETED') THEN PERFORM fail('IRREVERSIBLE_DELETION'); END IF;
 IF OLD.state='LIVE' AND NEW.state='DELETED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
 IF OLD.state='LIVE' AND NEW.state='DELETING' THEN
  IF EXISTS(SELECT FROM dependency_pins WHERE tenant_id=OLD.tenant_id AND resource_id=OLD.resource_id AND active) THEN PERFORM fail('PINNED_DEPENDENCY'); END IF;
  IF EXISTS(SELECT FROM versions WHERE tenant_id=OLD.tenant_id AND blob_resource_id=OLD.resource_id) OR EXISTS(SELECT FROM operations WHERE tenant_id=OLD.tenant_id AND payload_resource_id=OLD.resource_id) OR EXISTS(SELECT FROM resource_dependencies d JOIN dependency_resources r ON(r.tenant_id=d.tenant_id AND r.resource_id=d.resource_id) WHERE d.tenant_id=OLD.tenant_id AND d.dependency_id=OLD.resource_id AND r.state<>'DELETED') THEN PERFORM fail('RETAINED_REFERENCE'); END IF;
  IF NEW.deletion_fence<>OLD.deletion_fence+1 THEN PERFORM fail('LEASE_FENCED'); END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_resource BEFORE UPDATE ON dependency_resources FOR EACH ROW EXECUTE FUNCTION protect_resource();
CREATE FUNCTION protect_pin() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 PERFORM 1 FROM dependency_resources WHERE tenant_id=NEW.tenant_id AND resource_id=NEW.resource_id FOR UPDATE;
 IF NEW.active AND NOT EXISTS(SELECT FROM dependency_resources WHERE tenant_id=NEW.tenant_id AND resource_id=NEW.resource_id AND state='LIVE') THEN PERFORM fail('RESOURCE_DELETING'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_pin BEFORE INSERT OR UPDATE ON dependency_pins FOR EACH ROW EXECUTE FUNCTION protect_pin();
CREATE FUNCTION protect_version() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 PERFORM 1 FROM dependency_resources WHERE tenant_id=NEW.tenant_id AND resource_id=NEW.blob_resource_id FOR UPDATE;
 IF NOT EXISTS(SELECT FROM dependency_resources WHERE tenant_id=NEW.tenant_id AND resource_id=NEW.blob_resource_id AND kind='BLOB' AND state='LIVE' AND verified_at IS NOT NULL) THEN PERFORM fail('RESOURCE_DELETING'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_version BEFORE INSERT ON versions FOR EACH ROW EXECUTE FUNCTION protect_version();
CREATE FUNCTION mark_for_delete(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE t uuid:=current_tenant();r dependency_resources;BEGIN
 PERFORM store_role('steerarco_janitor');
 SELECT * INTO r FROM dependency_resources WHERE tenant_id=t AND resource_id=id FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 IF r.state='LIVE' THEN
  IF r.retain_until>clock_timestamp() THEN PERFORM fail('RETENTION_ACTIVE'); END IF;
  UPDATE dependency_resources SET state='DELETING',deletion_fence=deletion_fence+1 WHERE tenant_id=t AND resource_id=id RETURNING * INTO r;
  INSERT INTO deletion_jobs VALUES(t,id,r.storage_generation,r.deletion_fence,NULL);
 END IF;
 RETURN jsonb_build_object('state',r.state,'generation',r.storage_generation,'fence',r.deletion_fence::text);
END $$;
CREATE FUNCTION pending_deletions() RETURNS SETOF deletion_jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$ BEGIN
 PERFORM store_role('steerarco_janitor');RETURN QUERY SELECT * FROM deletion_jobs WHERE completed_at IS NULL ORDER BY tenant_id,resource_id;
END $$;
CREATE FUNCTION deletion_valid(id uuid,generation uuid,f bigint) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$BEGIN
 PERFORM store_role('steerarco_janitor');RETURN EXISTS(SELECT FROM dependency_resources WHERE tenant_id=current_tenant() AND resource_id=id AND storage_generation=generation AND deletion_fence=f AND state='DELETING');
END $$;
CREATE FUNCTION complete_deletion(id uuid,generation uuid,f bigint) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$BEGIN
 PERFORM store_role('steerarco_janitor');
 UPDATE dependency_resources SET state='DELETED' WHERE tenant_id=current_tenant() AND resource_id=id AND storage_generation=generation AND deletion_fence=f AND state='DELETING';
 IF FOUND THEN UPDATE deletion_jobs SET completed_at=clock_timestamp() WHERE tenant_id=current_tenant() AND resource_id=id AND fence=f; END IF;
END $$;

-- Current authority is checked after ranked root/scope locks. Recovery may use its
-- existing hold after task cancellation or child revocation; tenant stop/policy
-- and membership/ACL denial still block it without releasing retained capacity.
CREATE FUNCTION recovery_authority(t uuid,r uuid,s uuid,doc uuid,action text,is_restore boolean DEFAULT false) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE c jsonb;m memberships;sc jsonb;BEGIN
 m:=gate(true);
 IF EXISTS(SELECT FROM tenants WHERE tenant_id=t AND stopped) OR NOT EXISTS(SELECT FROM policy_versions p JOIN tenants q ON(q.tenant_id=p.tenant_id AND q.policy_epoch=p.epoch) WHERE p.tenant_id=t AND p.body->>'docs'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
 SELECT scope_body INTO sc FROM scopes WHERE tenant_id=t AND scope_id=s AND root_id=r;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r)) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF NOT coalesce(sc->'document_ids' ? doc::text,false) OR NOT EXISTS(SELECT FROM jsonb_array_elements(sc->'allowed_actions') a WHERE a->>'name'=action) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF NOT is_restore AND (EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=r AND (deadline<=clock_timestamp() OR lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW'))) OR EXISTS(SELECT FROM scopes WHERE tenant_id=t AND scope_id IN(SELECT scope_id FROM ancestor_ids(t,s)) AND revoked_at IS NOT NULL)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM documents WHERE tenant_id=t AND document_id=doc AND NOT coalesce(sc->'client_ids' ? client_id::text,false)) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF m.role NOT IN('owner','admin','reviewer') OR coalesce(m.entitlement->>'docs','false')<>'true' OR NOT coalesce(m.entitlement->'client_ids' ? (SELECT client_id::text FROM documents WHERE tenant_id=t AND document_id=doc),true) THEN PERFORM fail('POLICY_DENIED'); END IF;
END $$;
CREATE FUNCTION obligation_view(t uuid,id uuid) RETURNS jsonb LANGUAGE sql STABLE SET search_path=steerarco,pg_catalog AS $$
 SELECT to_jsonb(o)||jsonb_build_object('revision',o.revision::text,'head_version_id',d.head_version_id,'forward_binding_digest',p.binding_digest,'new_blob_resource_id',p.payload_resource_id,'proposed_content',p.binding->>'proposed_content','snapshot_digest',o.original_digest,
 'pins',(SELECT count(*)::text FROM dependency_pins WHERE tenant_id=t AND obligation_id=id AND active),
 'reservation_ids',(SELECT jsonb_agg(reservation_id) FROM reservations WHERE tenant_id=t AND obligation_id=id))
 FROM obligations o JOIN documents d ON(d.tenant_id=o.tenant_id AND d.document_id=o.target_document_id) JOIN operations p ON(p.tenant_id=o.tenant_id AND p.operation_id=o.forward_operation_id) WHERE o.tenant_id=t AND o.obligation_id=id
$$;
CREATE FUNCTION recovery_canonical(value_ jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path=steerarco,pg_catalog AS $$
DECLARE result text;BEGIN
 CASE jsonb_typeof(value_)
 WHEN 'object' THEN SELECT '{'||coalesce(string_agg(to_jsonb(key)::text||':'||recovery_canonical(value),',' ORDER BY key COLLATE "C"),'')||'}' INTO result FROM jsonb_each(value_);
 WHEN 'array' THEN SELECT '['||coalesce(string_agg(recovery_canonical(value),',' ORDER BY ord),'')||']' INTO result FROM jsonb_array_elements(value_) WITH ORDINALITY AS e(value,ord);
 WHEN 'number' THEN PERFORM fail('SEMANTIC_NUMBER_FORBIDDEN');
 ELSE result:=value_::text;
 END CASE;RETURN result;
END $$;
CREATE FUNCTION local_operation(t uuid,r uuid,s uuid,id uuid,slot text,mode_ text,blob uuid,binding_ jsonb,action_ text,deadline_ timestamptz) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE hash_ text;config_ text; BEGIN
 hash_:=encode(sha256(convert_to(E'steerarco:document_binding:1\n'||recovery_canonical(binding_),'UTF8')),'hex'); config_:=encode(sha256(convert_to('controlled-store/AES-256-GCM/1','UTF8')),'hex');
 INSERT INTO effect_slots VALUES(t,r,slot,1);
 INSERT INTO operations(tenant_id,root_id,scope_id,operation_id,mode,slot_name,generation,node_id,action_digest,contract_revision,plan_revision,policy_epoch,request_digest,binding_digest,payload_resource_id,adapter_config_digest,provider_key,state,retry_until,binding,requested_by)
 SELECT t,r,s,id,mode_,slot,1,gen_random_uuid(),(SELECT a->>'digest' FROM scopes sc CROSS JOIN LATERAL jsonb_array_elements(sc.scope_body->'allowed_actions') a WHERE sc.tenant_id=t AND sc.scope_id=s AND a->>'name'=split_part(action_,'/',1) LIMIT 1),roots.current_revision,1,tenants.policy_epoch,hash_,hash_,blob,config_,id::text,'PROPOSED',deadline_,binding_,current_principal() FROM roots JOIN tenants USING(tenant_id) WHERE tenant_id=t AND root_id=r;
END $$;
CREATE FUNCTION finish_local_operation(t uuid,id uuid,evidence_ jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE o operations;BEGIN
 UPDATE operations SET state='DISPATCH_COMMITTED',dispatch_committed_at=clock_timestamp() WHERE tenant_id=t AND operation_id=id;
 UPDATE operations SET state='ATTEMPT_STARTED',attempt_count=1,first_attempt_at=clock_timestamp(),fence=fence+1 WHERE tenant_id=t AND operation_id=id RETURNING * INTO o;
 INSERT INTO attempts VALUES(t,id,1,o.fence,o.request_digest,clock_timestamp(),clock_timestamp(),0,'ACCEPTED');
 INSERT INTO receipts VALUES(t,gen_random_uuid(),id,1,'ACCEPTED',NULL,evidence_,encode(sha256(convert_to(evidence_::text,'UTF8')),'hex'));
 UPDATE operations SET state='SUCCEEDED' WHERE tenant_id=t AND operation_id=id;
END $$;
CREATE FUNCTION recovery_cached(route_ text,key_ text,request_ jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE x command_dedup;h text:=encode(sha256(convert_to(request_::text,'UTF8')),'hex');BEGIN
 PERFORM gate(true);
 SELECT * INTO x FROM command_dedup WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route=route_ AND command_key=key_;
 IF FOUND THEN IF x.request_digest<>h THEN PERFORM fail('COMMAND_KEY_CONFLICT'); END IF; RETURN x.response_reference; END IF;
 RETURN NULL;
END $$;
CREATE FUNCTION recovery_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;decision recovery_reviews;r uuid;s uuid;doc uuid;blob uuid;original_blob uuid;v uuid;head uuid;ob uuid;op uuid;ids uuid[];newids uuid[];allids uuid[];d documents;o obligations;operation_ operations;response jsonb;cached jsonb;c jsonb;rev bigint;expiry timestamptz;binding_ jsonb;review uuid;h text; BEGIN
 m:=gate(true);
 IF length(key_) NOT BETWEEN 1 AND 128 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 -- Serializes duplicate commands only, before the ranked transaction locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||route_||key_,0));
 cached:=recovery_cached(route_,key_,p->'request'); IF cached IS NOT NULL THEN RETURN cached; END IF;
 IF route_ IN('seed','prepare') THEN
  r:=(p->>'root_id')::uuid;SELECT root_scope_id INTO s FROM roots WHERE tenant_id=t AND root_id=r;doc:=(p->>'document_id')::uuid;
 ELSE
  IF route_='human-edit' THEN
   doc:=(p->>'document_id')::uuid;
   SELECT * INTO o FROM obligations WHERE tenant_id=t AND target_document_id=doc ORDER BY authority_expires_at DESC LIMIT 1;
  ELSE
   ob:=(p->>'obligation_id')::uuid;SELECT * INTO o FROM obligations WHERE tenant_id=t AND obligation_id=ob;
  END IF;
  IF o.obligation_id IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
  r:=o.root_id;s:=o.scope_id;doc:=o.target_document_id;
 END IF;
 PERFORM lock_chain(t,r,s);
 IF route_ NOT IN('seed','prepare','human-edit') THEN
  SELECT * INTO operation_ FROM operations WHERE tenant_id=t AND operation_id=o.forward_operation_id FOR UPDATE;
 END IF;
 SELECT * INTO d FROM documents WHERE tenant_id=t AND document_id=doc FOR UPDATE;
 IF route_ NOT IN('seed','prepare','human-edit') THEN SELECT * INTO o FROM obligations WHERE tenant_id=t AND obligation_id=ob FOR UPDATE; END IF;
 IF route_='seed' THEN
  PERFORM recovery_authority(t,r,s,doc,'docs.prepare_recovery');
  IF d.document_id IS NULL THEN
   blob:=(p->>'blob_id')::uuid;ids:=verified_closure(t,blob,(p->>'verification_id')::uuid);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
   PERFORM verified_closure(t,blob,(p->>'verification_id')::uuid);
   SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
   INSERT INTO documents VALUES(t,doc,(c->>'client_id')::uuid,NULL,1,jsonb_build_object('classification','INTERNAL'));
   v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,blob,NULL,NULL);
   UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc;
  ELSE v:=d.head_version_id; END IF;
  response:=jsonb_build_object('document_id',doc,'head_version_id',v);
 ELSIF route_='prepare' THEN
  PERFORM recovery_authority(t,r,s,doc,'docs.prepare_recovery');
  PERFORM recovery_authority(t,r,s,doc,'docs.overwrite');
  PERFORM recovery_authority(t,r,s,doc,'docs.restore');
  IF d.head_version_id IS DISTINCT FROM (p->>'expected_head_version')::uuid THEN PERFORM fail('VERSION_CHANGED'); END IF;
  IF EXISTS(SELECT FROM obligations WHERE tenant_id=t AND target_document_id=doc AND state IN('PREPARED','ACTIVE','RESTORING','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED')) THEN PERFORM fail('UNRESOLVED_OBLIGATION'); END IF;
  SELECT blob_resource_id INTO original_blob FROM versions WHERE tenant_id=t AND document_id=doc AND version_id=d.head_version_id;
  blob:=(p->>'new_blob_id')::uuid;
  ids:=verified_closure(t,original_blob,(p->>'verification_id')::uuid);newids:=verified_closure(t,blob,(p->>'new_verification_id')::uuid);allids:=ids||newids;
  PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(allids) ORDER BY resource_id FOR UPDATE;
  PERFORM verified_closure(t,original_blob,(p->>'verification_id')::uuid);PERFORM verified_closure(t,blob,(p->>'new_verification_id')::uuid);
  SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r);
  expiry:=clock_timestamp()+make_interval(secs=>least(quantity(c->'recovery'->>'authority_ttl_seconds'),259200)::double precision);
  IF expiry<=clock_timestamp() THEN PERFORM fail('RECOVERY_AUTHORITY_EXPIRED'); END IF;
  ob:=gen_random_uuid();op:=gen_random_uuid();
  binding_:=jsonb_build_object('document_id',doc,'expected_head_version',d.head_version_id,'blob_id',blob,'sha256',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=blob),'proposed_content',p->>'proposed_content','acl_revision',d.acl_revision::text);
  PERFORM local_operation(t,r,s,op,'document-forward-'||ob::text,'FORWARD',blob,binding_,'docs.overwrite/1',expiry);
  INSERT INTO obligations(tenant_id,obligation_id,root_id,scope_id,target_document_id,original_version_id,snapshot_resource_id,key_resource_id,forward_operation_id,state,revision,authority_expires_at,ordinary_retention_until,original_digest,original_label,document_acl_revision)
  VALUES(t,ob,r,s,doc,d.head_version_id,original_blob,(SELECT resource_id FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) AND kind='KEY_VERSION'),op,'PREPARED',1,expiry,clock_timestamp()+interval '7 days',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=original_blob),d.label,d.acl_revision);
  PERFORM ledger_hold(t,r,s,NULL,ob,'write_ops',1);PERFORM ledger_hold(t,r,s,NULL,ob,'attempt_calls',1);
  PERFORM ledger_hold(t,r,s,op,NULL,'write_ops',1);
  UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=op;
  INSERT INTO dependency_pins SELECT t,gen_random_uuid(),x,NULL,ob,true FROM unnest(ids) x;
  INSERT INTO dependency_pins SELECT t,gen_random_uuid(),x,op,NULL,true FROM unnest(newids) x;
  PERFORM append_event(t,r,'obligation.prepared',jsonb_build_object('obligation_id',ob,'document_id',doc,'original_digest',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=original_blob)));
  response:=obligation_view(t,ob);
 ELSIF route_='overwrite' THEN
  IF o.state='ACTIVE' THEN response:=obligation_view(t,ob);
  ELSE
   PERFORM recovery_authority(t,r,s,doc,'docs.overwrite');PERFORM recovery_authority(t,r,s,doc,'docs.restore');
   IF o.state<>'PREPARED' THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF o.authority_expires_at<=clock_timestamp() THEN PERFORM fail('RECOVERY_AUTHORITY_EXPIRED'); END IF;
   IF d.head_version_id<>o.original_version_id OR d.acl_revision IS DISTINCT FROM o.document_acl_revision OR d.label IS DISTINCT FROM o.original_label THEN PERFORM fail('VERSION_CHANGED'); END IF;
   IF p->>'approval_digest' IS DISTINCT FROM operation_.binding_digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   IF operation_.policy_epoch<>(SELECT policy_epoch FROM tenants WHERE tenant_id=t) OR operation_.contract_revision<>(SELECT current_revision FROM roots WHERE tenant_id=t AND root_id=r) THEN PERFORM fail('VERSION_CHANGED'); END IF;
   ids:=verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);newids:=verified_closure(t,operation_.payload_resource_id,(p->>'new_verification_id')::uuid);
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids||newids) ORDER BY resource_id FOR UPDATE;
   PERFORM verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);PERFORM verified_closure(t,operation_.payload_resource_id,(p->>'new_verification_id')::uuid);
   IF EXISTS(SELECT FROM unnest(ids) required_id WHERE NOT EXISTS(SELECT FROM dependency_pins WHERE tenant_id=t AND obligation_id=ob AND resource_id=required_id AND active)) OR NOT EXISTS(SELECT FROM reservations WHERE tenant_id=t AND obligation_id=ob AND dimension='write_ops' AND state='HELD') THEN PERFORM fail('RECOVERY_HOLD_MISSING'); END IF;
   PERFORM ledger_hold(t,r,s,operation_.operation_id,NULL,'attempt_calls',1);
   review:=gen_random_uuid();
   INSERT INTO review_challenges VALUES(t,review,operation_.operation_id,operation_.binding_digest,encode(sha256(convert_to(review::text,'UTF8')),'hex'),o.authority_expires_at);
   INSERT INTO approvals VALUES(t,gen_random_uuid(),review,operation_.operation_id,actor,operation_.binding_digest,'APPROVE',operation_.policy_epoch,m.revision,clock_timestamp(),o.authority_expires_at,o.authority_expires_at,1,0);
   v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,operation_.payload_resource_id,d.head_version_id,operation_.operation_id);
   UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc AND head_version_id=o.original_version_id;
   IF NOT FOUND THEN PERFORM fail('RECOVERY_CONFLICT'); END IF;
   PERFORM finish_local_operation(t,operation_.operation_id,jsonb_build_object('document_id',doc,'result_version_id',v));
   PERFORM ledger_settle(t,operation_.operation_id,NULL,true);
   UPDATE obligations SET state='ACTIVE',forward_result_version_id=v,revision=revision+1 WHERE tenant_id=t AND obligation_id=ob;
   UPDATE dependency_pins SET active=false WHERE tenant_id=t AND operation_id=operation_.operation_id AND active;
   PERFORM append_event(t,r,'obligation.active',jsonb_build_object('obligation_id',ob,'result_version_id',v));
   response:=obligation_view(t,ob);
  END IF;
 ELSIF route_='restore' THEN
  IF o.state='RESTORED' THEN response:=obligation_view(t,ob);
  ELSE
   PERFORM recovery_authority(t,r,s,doc,'docs.restore',true);
   IF o.revision<>quantity(p->>'expected_revision') THEN PERFORM fail('VERSION_CHANGED'); END IF;
   IF o.state NOT IN('ACTIVE','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   IF o.authority_expires_at<=clock_timestamp() THEN
    UPDATE obligations SET state='EXPIRED_NEEDS_REVIEW',revision=revision+1 WHERE tenant_id=t AND obligation_id=ob;
    PERFORM append_event(t,r,'obligation.authority_expired',jsonb_build_object('obligation_id',ob));
    response:=obligation_view(t,ob)||jsonb_build_object('reason_code','RECOVERY_AUTHORITY_EXPIRED');
   ELSIF d.head_version_id<>o.forward_result_version_id OR (p->>'expected_head_version')::uuid IS DISTINCT FROM o.forward_result_version_id THEN
    UPDATE obligations SET state='CONFLICT',revision=revision+1 WHERE tenant_id=t AND obligation_id=ob;
    PERFORM append_event(t,r,'obligation.conflicted',jsonb_build_object('obligation_id',ob,'current_head',d.head_version_id));
    response:=obligation_view(t,ob)||jsonb_build_object('reason_code','RECOVERY_CONFLICT');
   ELSE
    IF d.acl_revision IS DISTINCT FROM o.document_acl_revision OR d.label IS DISTINCT FROM o.original_label THEN PERFORM fail('POLICY_DENIED'); END IF;
    ids:=verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);
    PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
    PERFORM verified_closure(t,o.snapshot_resource_id,(p->>'verification_id')::uuid);
    IF EXISTS(SELECT FROM unnest(ids) required_id WHERE NOT EXISTS(SELECT FROM dependency_pins WHERE tenant_id=t AND obligation_id=ob AND resource_id=required_id AND active)) OR EXISTS(SELECT FROM reservations WHERE tenant_id=t AND obligation_id=ob AND (state<>'HELD' OR consumed_by_operation_id IS NOT NULL)) THEN PERFORM fail('RECOVERY_HOLD_MISSING'); END IF;
    op:=gen_random_uuid();binding_:=jsonb_build_object('obligation_id',ob,'original_digest',o.original_digest,'expected_head_version',o.forward_result_version_id,'snapshot_resource_id',o.snapshot_resource_id);
    PERFORM local_operation(t,r,s,op,'document-restore-'||ob::text,'RECOVERY',o.snapshot_resource_id,binding_,'docs.restore/1',o.authority_expires_at);
    UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=op;
    UPDATE reservations SET consumed_by_operation_id=op WHERE tenant_id=t AND obligation_id=ob AND consumed_by_operation_id IS NULL;
    UPDATE tenant_reservations SET consumed_by_operation_id=op WHERE tenant_id=t AND obligation_id=ob AND consumed_by_operation_id IS NULL;
    v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,o.snapshot_resource_id,d.head_version_id,op);
    UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc AND head_version_id=o.forward_result_version_id;
    IF NOT FOUND THEN PERFORM fail('RECOVERY_CONFLICT'); END IF;
    PERFORM finish_local_operation(t,op,jsonb_build_object('obligation_id',ob,'restored_version_id',v,'original_digest',o.original_digest));
    PERFORM ledger_settle(t,NULL,ob,true);
    UPDATE obligations SET state='RESTORED',restore_operation_id=op,restored_version_id=v,revision=revision+1 WHERE tenant_id=t AND obligation_id=ob;
    UPDATE dependency_pins SET active=false WHERE tenant_id=t AND obligation_id=ob AND active;
    PERFORM append_event(t,r,'obligation.restored',jsonb_build_object('obligation_id',ob,'restored_version_id',v,'consumed_hold',true));
    response:=obligation_view(t,ob);
   END IF;
  END IF;
 ELSIF route_='review' THEN
  IF o.state IN('RESTORED','CLOSED_NO_WRITE','CLOSED_SUCCESS','ABANDONED_BY_OWNER') THEN PERFORM fail('INVALID_TRANSITION'); END IF;
  IF p->>'action' NOT IN('retain','abandon','close-success','renew') OR length(coalesce(p->>'reason',''))<8 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  PERFORM recovery_authority(t,r,s,doc,'docs.restore',true);
  review:=gen_random_uuid();
  binding_:=jsonb_build_object('obligation_id',ob,'revision',o.revision::text,'target_document_id',doc,'original_digest',o.original_digest,'snapshot_resource_id',o.snapshot_resource_id,'action',p->>'action','reason',p->>'reason','consequence',CASE WHEN p->>'action'='abandon' THEN 'Release this document restoration promise; retain independent references and all unresolved send accounting.' ELSE 'Change this document recovery decision only; preserve expected-head condition and independent effect accounting.' END,'review_at',p->>'review_at');
  h:=encode(sha256(convert_to(E'steerarco:recovery_decision:1\n'||recovery_canonical(binding_),'UTF8')),'hex');
  INSERT INTO recovery_reviews VALUES(t,review,ob,o.revision,p->>'action',binding_,h,actor,clock_timestamp()+interval '10 minutes');
  response:=jsonb_build_object('review_id',review,'binding_digest',h,'binding',binding_);
 ELSIF route_ IN('retain','abandon','close-success','renew') THEN
  SELECT * INTO decision FROM recovery_reviews WHERE tenant_id=t AND review_id=(p->>'review_id')::uuid;
  IF NOT FOUND OR decision.actor_id<>actor OR decision.obligation_id<>ob OR decision.action<>route_ OR decision.binding_digest IS DISTINCT FROM p->>'binding_digest' OR decision.expires_at<=clock_timestamp() OR decision.revision<>o.revision THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  PERFORM recovery_authority(t,r,s,doc,'docs.restore',true);
  IF route_='retain' THEN
   IF (decision.binding->>'review_at')::timestamptz<=clock_timestamp() OR decision.binding->>'review_at' IS NULL THEN PERFORM fail('INVALID_SCHEMA'); END IF;
   UPDATE obligations SET state='RETAINED',revision=revision+1,review_at=(decision.binding->>'review_at')::timestamptz,owner_acknowledgment=decision.binding WHERE tenant_id=t AND obligation_id=ob;
  ELSIF route_='renew' THEN
   IF m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
   UPDATE obligations SET authority_expires_at=clock_timestamp()+interval '72 hours',revision=revision+1,owner_acknowledgment=decision.binding,state=CASE WHEN forward_result_version_id IS NULL THEN 'PREPARED'::obligation_state WHEN d.head_version_id=forward_result_version_id THEN 'ACTIVE'::obligation_state ELSE 'CONFLICT'::obligation_state END WHERE tenant_id=t AND obligation_id=ob;
  ELSE
   IF route_='close-success' AND (o.forward_result_version_id IS NULL OR NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=r AND outcome='SUCCEEDED') OR EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=r AND state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN'))) THEN PERFORM fail('GOAL_NOT_VERIFIED'); END IF;
   SELECT array_agg(resource_id ORDER BY resource_id) INTO ids FROM dependency_pins WHERE tenant_id=t AND (obligation_id=ob OR operation_id=o.forward_operation_id) AND active;
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
   -- Only this recovery obligation is released. Other uncertain operations keep holds.
   PERFORM ledger_settle(t,NULL,ob,false);
   UPDATE dependency_pins SET active=false WHERE tenant_id=t AND obligation_id=ob AND active;
   IF operation_.state='RESERVED' AND operation_.attempt_count=0 THEN
    PERFORM ledger_settle(t,o.forward_operation_id,NULL,false);
    UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=o.forward_operation_id;
    UPDATE dependency_pins SET active=false WHERE tenant_id=t AND operation_id=o.forward_operation_id AND active;
   END IF;
   UPDATE obligations SET state=CASE WHEN route_='abandon' THEN 'ABANDONED_BY_OWNER'::obligation_state ELSE 'CLOSED_SUCCESS'::obligation_state END,revision=revision+1,owner_acknowledgment=decision.binding WHERE tenant_id=t AND obligation_id=ob;
  END IF;
  INSERT INTO resolution_records VALUES(t,gen_random_uuid(),NULL,ob,actor,route_,decision.binding,decision.binding_digest);
  PERFORM append_event(t,r,'obligation.'||route_,jsonb_build_object('obligation_id',ob,'review_id',decision.review_id));
  response:=obligation_view(t,ob);
 ELSIF route_='human-edit' THEN
  IF NOT EXISTS(SELECT FROM documents WHERE tenant_id=t AND document_id=doc) OR coalesce(m.entitlement->>'docs','false')<>'true' OR NOT coalesce(m.entitlement->'client_ids' ? d.client_id::text,false) OR EXISTS(SELECT FROM tenants WHERE tenant_id=t AND stopped) OR NOT EXISTS(SELECT FROM policy_versions p JOIN tenants q ON(q.tenant_id=p.tenant_id AND q.policy_epoch=p.epoch) WHERE p.tenant_id=t AND p.body->>'docs'='true') THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF d.head_version_id IS DISTINCT FROM (p->>'expected_head_version')::uuid THEN PERFORM fail('VERSION_CHANGED'); END IF;
  blob:=(p->>'blob_id')::uuid;ids:=verified_closure(t,blob,(p->>'verification_id')::uuid);
  PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=ANY(ids) ORDER BY resource_id FOR UPDATE;
  PERFORM verified_closure(t,blob,(p->>'verification_id')::uuid);
  -- Entitled human edit is outside the task budget, but still charged to tenant quota.
  UPDATE tenant_quotas SET spent=spent+1 WHERE tenant_id=t AND dimension='write_ops' AND approved-spent-held>=1;
  IF NOT FOUND THEN PERFORM fail('BUDGET_EXCEEDED'); END IF;
  v:=gen_random_uuid();INSERT INTO versions VALUES(t,doc,v,blob,d.head_version_id,NULL);
  UPDATE documents SET head_version_id=v WHERE tenant_id=t AND document_id=doc AND head_version_id=d.head_version_id;
  PERFORM append_event(t,r,'document.human_edited',jsonb_build_object('document_id',doc,'result_version_id',v));
  response:=jsonb_build_object('document_id',doc,'head_version_id',v,'sha256',(SELECT digest FROM dependency_resources WHERE tenant_id=t AND resource_id=blob));
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');
 END IF;
 h:=encode(sha256(convert_to((p->'request')::text,'UTF8')),'hex');
 INSERT INTO command_dedup VALUES(t,actor,route_,key_,h,response);
 RETURN response;
END $$;
CREATE FUNCTION recovery_inspect(root_ uuid DEFAULT NULL,obligation_ uuid DEFAULT NULL,document_ uuid DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE t uuid:=current_tenant();result jsonb;m memberships;client uuid;BEGIN
 m:=gate(true);
 IF m.role NOT IN('owner','admin','reviewer') OR m.entitlement->>'docs' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF obligation_ IS NOT NULL THEN result:=obligation_view(t,obligation_);
 ELSIF document_ IS NOT NULL THEN SELECT to_jsonb(d)||jsonb_build_object('blob_id',v.blob_resource_id) INTO result FROM documents d LEFT JOIN versions v ON(v.tenant_id=d.tenant_id AND v.document_id=d.document_id AND v.version_id=d.head_version_id) WHERE d.tenant_id=t AND d.document_id=document_;
 ELSE SELECT jsonb_build_object('root',to_jsonb(r),'contract',c.body,'obligations',coalesce((SELECT jsonb_agg(obligation_view(t,obligation_id)) FROM obligations WHERE tenant_id=t AND root_id=root_),'[]'::jsonb)) INTO result FROM roots r JOIN contract_revisions c ON(c.tenant_id=r.tenant_id AND c.root_id=r.root_id AND c.revision=r.current_revision) WHERE r.tenant_id=t AND r.root_id=root_; END IF;
 IF result IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
 IF obligation_ IS NOT NULL THEN SELECT client_id INTO client FROM documents WHERE tenant_id=t AND document_id=(result->>'target_document_id')::uuid; ELSIF document_ IS NOT NULL THEN client:=(result->>'client_id')::uuid; ELSE client:=(result->'contract'->>'client_id')::uuid; END IF;
 IF NOT coalesce(m.entitlement->'client_ids' ? client::text,false) THEN PERFORM fail('POLICY_DENIED'); END IF;RETURN result;
END $$;

CREATE FUNCTION protect_obligation() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog AS $$BEGIN
 IF (to_jsonb(NEW)-ARRAY['state','revision','forward_result_version_id','restore_operation_id','restored_version_id','authority_expires_at','owner_acknowledgment','review_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','revision','forward_result_version_id','restore_operation_id','restored_version_id','authority_expires_at','owner_acknowledgment','review_at']) THEN PERFORM fail('IMMUTABLE_RECORD'); END IF;
 IF OLD.state IN('RESTORED','CLOSED_NO_WRITE','CLOSED_SUCCESS','ABANDONED_BY_OWNER') AND NEW IS DISTINCT FROM OLD THEN PERFORM fail('INVALID_TRANSITION'); END IF;
 IF OLD.forward_result_version_id IS NOT NULL AND NEW.forward_result_version_id IS DISTINCT FROM OLD.forward_result_version_id THEN PERFORM fail('IMMUTABLE_RECORD'); END IF;
 IF NEW.revision<>OLD.revision+1 THEN PERFORM fail('VERSION_CHANGED'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_obligation BEFORE UPDATE ON obligations FOR EACH ROW EXECUTE FUNCTION protect_obligation();
CREATE TRIGGER immutable_recovery_review BEFORE UPDATE OR DELETE ON recovery_reviews FOR EACH ROW EXECUTE FUNCTION immutable_row();
DO $$DECLARE n text;BEGIN FOREACH n IN ARRAY ARRAY['resource_dependencies','storage_verifications','storage_quotas','deletion_jobs','recovery_reviews'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY tenant ON %I USING (tenant_id=current_tenant()) WITH CHECK (tenant_id=current_tenant())',n);
 EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
END LOOP;END$$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA steerarco FROM PUBLIC;
GRANT USAGE ON SCHEMA steerarco TO steerarco_writer,steerarco_janitor,steerarco_recovery;
GRANT EXECUTE ON FUNCTION register_resources(jsonb),resource_bundle(uuid),verify_resources(uuid[]) TO steerarco_writer;
GRANT EXECUTE ON FUNCTION mark_for_delete(uuid),pending_deletions(),deletion_valid(uuid,uuid,bigint),complete_deletion(uuid,uuid,bigint) TO steerarco_janitor;
GRANT EXECUTE ON FUNCTION recovery_command(text,text,jsonb),recovery_cached(text,text,jsonb),recovery_inspect(uuid,uuid,uuid) TO steerarco_api,steerarco_recovery;
INSERT INTO schema_migrations(version) VALUES('003_recovery');
COMMIT;
