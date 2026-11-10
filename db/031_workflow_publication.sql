-- REQ-12 / C4: editing, independent publication and job approval are separate.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE workflow_drafts (
 tenant_id uuid NOT NULL REFERENCES tenants, draft_id uuid NOT NULL, author_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), program jsonb NOT NULL, layout jsonb NOT NULL, base_digest digest256,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,draft_id));
CREATE TABLE workflow_versions (
 tenant_id uuid NOT NULL REFERENCES tenants, digest digest256 NOT NULL, name text NOT NULL,
 author_id uuid NOT NULL, publisher_id uuid NOT NULL CHECK(author_id<>publisher_id),
 draft_id uuid NOT NULL, draft_revision bigint NOT NULL, template_id text NOT NULL REFERENCES reviewed_obligation_templates,
 program jsonb NOT NULL, compiled jsonb NOT NULL, compiler_digest digest256 NOT NULL, registry_digest digest256 NOT NULL,
 published_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,digest),
 FOREIGN KEY(tenant_id,draft_id) REFERENCES workflow_drafts);
ALTER TABLE workflow_drafts ADD FOREIGN KEY(tenant_id,base_digest) REFERENCES workflow_versions(tenant_id,digest);
CREATE TABLE workflow_layouts (
 tenant_id uuid NOT NULL, digest digest256 NOT NULL, revision bigint NOT NULL DEFAULT 1, layout jsonb NOT NULL,
 PRIMARY KEY(tenant_id,digest), FOREIGN KEY(tenant_id,digest) REFERENCES workflow_versions);
CREATE TABLE workflow_revocations (
 tenant_id uuid NOT NULL, digest digest256 NOT NULL, actor_id uuid NOT NULL, reason text NOT NULL,
 revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,digest), FOREIGN KEY(tenant_id,digest) REFERENCES workflow_versions);
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['workflow_versions','workflow_revocations'] LOOP
  EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['workflow_drafts','workflow_versions','workflow_layouts','workflow_revocations'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;

CREATE FUNCTION workflow_read(kind_ text,id_ text DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; d workflow_drafts; v workflow_versions;BEGIN
 m:=gate();
 IF m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF kind_='versions' THEN
  RETURN coalesce((SELECT jsonb_agg(jsonb_build_object('digest',v_.digest,'name',v_.name,'author_id',v_.author_id,
   'publisher_id',v_.publisher_id,'template_id',v_.template_id,'published_at',v_.published_at,
   'revoked',EXISTS(SELECT FROM workflow_revocations r WHERE r.tenant_id=t AND r.digest=v_.digest)) ORDER BY v_.published_at DESC)
   FROM workflow_versions v_ WHERE v_.tenant_id=t),'[]');
 ELSIF kind_='drafts' THEN
  RETURN coalesce((SELECT jsonb_agg(to_jsonb(d_) ORDER BY d_.updated_at DESC) FROM workflow_drafts d_ WHERE d_.tenant_id=t
   AND (d_.author_id=current_principal() OR EXISTS(SELECT FROM workflow_role_grants WHERE tenant_id=t AND principal_id=current_principal() AND capability='publisher' AND revoked_at IS NULL))),'[]');
 ELSIF kind_='draft' THEN
  SELECT * INTO d FROM workflow_drafts WHERE tenant_id=t AND draft_id=id_::uuid;
  IF NOT FOUND OR (d.author_id<>current_principal() AND NOT EXISTS(SELECT FROM workflow_role_grants WHERE tenant_id=t AND principal_id=current_principal() AND capability='publisher' AND revoked_at IS NULL)) THEN PERFORM fail('NOT_FOUND'); END IF;
  RETURN to_jsonb(d);
 ELSIF kind_='version' THEN
  SELECT * INTO v FROM workflow_versions WHERE tenant_id=t AND digest=id_;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  RETURN to_jsonb(v)||jsonb_build_object('layout',(SELECT to_jsonb(l) FROM workflow_layouts l WHERE tenant_id=t AND digest=v.digest),
   'revocation',(SELECT to_jsonb(r) FROM workflow_revocations r WHERE tenant_id=t AND digest=v.digest));
 END IF;
 PERFORM fail('UNSUPPORTED_COMMAND'); RETURN NULL;
END$$;

CREATE FUNCTION workflow_author_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; d workflow_drafts; v workflow_versions; required_ text; h text;
 old command_dedup; result jsonb; c jsonb; ref reviewed_obligation_templates; base_ text;BEGIN
 PERFORM require_authority(); m:=gate(true);
 required_:=CASE route_ WHEN 'publish' THEN 'publisher' WHEN 'draft' THEN 'author' WHEN 'layout' THEN 'author' ELSE NULL END;
 IF required_ IS NULL THEN PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 PERFORM 1 FROM workflow_role_grants WHERE tenant_id=t AND principal_id=current_principal() AND capability=required_ AND revoked_at IS NULL FOR SHARE;
 IF NOT FOUND THEN PERFORM fail('WORKFLOW_ROLE_REQUIRED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p) IS DISTINCT FROM 'object' OR octet_length(p::text)>1048576 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('workflow-command-'||route_,p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'workflow.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='workflow.'||route_ AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN old.response_reference; END IF;
 IF route_='draft' THEN
  IF NOT p ?& ARRAY['draft_id','expected_revision','program','layout'] OR (p-ARRAY['draft_id','expected_revision','program','layout','base_digest'])<>'{}'
   OR p->'program'->>'schema_version' IS DISTINCT FROM 'steerarco.workflow/2' OR jsonb_typeof(p->'layout') IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'workflow-draft:'||(p->>'draft_id'),0));
  SELECT * INTO d FROM workflow_drafts WHERE tenant_id=t AND draft_id=(p->>'draft_id')::uuid FOR UPDATE;
  IF FOUND AND d.author_id<>current_principal() THEN PERFORM fail('DRAFT_AUTHOR_REQUIRED'); END IF;
  IF quantity(p->>'expected_revision')<>coalesce(d.revision,0) THEN PERFORM fail('VERSION_CHANGED'); END IF;
  base_:=coalesce((SELECT digest FROM workflow_versions WHERE tenant_id=t AND draft_id=d.draft_id ORDER BY draft_revision DESC LIMIT 1),d.base_digest,p->>'base_digest');
  IF base_ IS NOT NULL AND NOT EXISTS(SELECT FROM workflow_versions WHERE tenant_id=t AND digest=base_) THEN PERFORM fail('NOT_FOUND'); END IF;
  INSERT INTO workflow_drafts(tenant_id,draft_id,author_id,revision,program,layout,base_digest)
   VALUES(t,(p->>'draft_id')::uuid,current_principal(),1,p->'program',p->'layout',base_)
   ON CONFLICT(tenant_id,draft_id) DO UPDATE SET program=EXCLUDED.program,layout=EXCLUDED.layout,
    base_digest=EXCLUDED.base_digest,revision=workflow_drafts.revision+1,updated_at=clock_timestamp() RETURNING to_jsonb(workflow_drafts.*) INTO result;
 ELSIF route_='publish' THEN
  IF NOT p ?& ARRAY['draft_id','expected_revision','digest','compiled'] OR (p-ARRAY['draft_id','expected_revision','digest','compiled'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  SELECT * INTO d FROM workflow_drafts WHERE tenant_id=t AND draft_id=(p->>'draft_id')::uuid FOR UPDATE;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  IF d.author_id=current_principal() THEN PERFORM fail('INDEPENDENT_PUBLISHER_REQUIRED'); END IF;
  IF quantity(p->>'expected_revision')<>d.revision THEN PERFORM fail('VERSION_CHANGED'); END IF;
  c:=p->'compiled';
  SELECT * INTO ref FROM reviewed_obligation_templates WHERE template_id=d.program->>'template_id';
  IF NOT FOUND OR c->>'schema_version' IS DISTINCT FROM 'steerarco.compiled_workflow/2' OR c->'program' IS DISTINCT FROM d.program
   OR p->>'digest' IS DISTINCT FROM kernel_semantic_digest('workflow',d.program) OR c->>'digest' IS DISTINCT FROM p->>'digest'
   OR c->'validation'->>'valid' IS DISTINCT FROM 'true' OR c->'validation'->>'authorization' IS DISTINCT FROM 'false'
   OR c->'validation'->>'semantic_digest' IS DISTINCT FROM p->>'digest'
   OR c->'effect_roles' IS DISTINCT FROM ref.body->'required_effect_roles'
   OR c->'terminal_predicates' IS DISTINCT FROM d.program->'goal' OR NOT (c->'terminal_predicates') @> (ref.body->'terminal_predicates')
   THEN PERFORM fail('VALIDATED_PUBLICATION_REQUIRED'); END IF;
  INSERT INTO workflow_versions(tenant_id,digest,name,author_id,publisher_id,draft_id,draft_revision,template_id,program,compiled,compiler_digest,registry_digest)
   VALUES(t,p->>'digest',d.program->>'name',d.author_id,current_principal(),d.draft_id,d.revision,ref.template_id,d.program,c,c->>'compiler_digest',c->>'registry_digest')
   ON CONFLICT(tenant_id,digest) DO NOTHING;
  IF EXISTS(SELECT FROM workflow_revocations WHERE tenant_id=t AND digest=p->>'digest') THEN PERFORM fail('WORKFLOW_REVOKED'); END IF;
  INSERT INTO workflow_layouts(tenant_id,digest,layout) VALUES(t,p->>'digest',d.layout) ON CONFLICT DO NOTHING;
  result:=workflow_read('version',p->>'digest');
 ELSE
  IF NOT p ?& ARRAY['digest','expected_revision','layout'] OR (p-ARRAY['digest','expected_revision','layout'])<>'{}' OR jsonb_typeof(p->'layout') IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  SELECT * INTO v FROM workflow_versions WHERE tenant_id=t AND digest=p->>'digest' FOR SHARE;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  UPDATE workflow_layouts SET layout=p->'layout',revision=revision+1 WHERE tenant_id=t AND digest=v.digest AND revision=quantity(p->>'expected_revision');
  IF NOT FOUND THEN PERFORM fail('VERSION_CHANGED'); END IF;
  result:=workflow_read('version',v.digest);
 END IF;
 PERFORM authority_audit('workflow.'||route_,key_,p-'compiled');
 INSERT INTO command_dedup VALUES(t,current_principal(),'workflow.'||route_,key_,h,result);
 RETURN result;
END$$;

CREATE FUNCTION workflow_revoke(key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE t uuid:=current_tenant(); m memberships; v workflow_versions; result jsonb; h text; old command_dedup;BEGIN
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR (m.role NOT IN('owner','admin') AND NOT EXISTS(SELECT FROM workflow_role_grants WHERE tenant_id=t AND principal_id=current_principal() AND capability='publisher' AND revoked_at IS NULL)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR NOT p ?& ARRAY['digest','reason'] OR (p-ARRAY['digest','reason'])<>'{}'
  OR coalesce(length(p->>'reason'),0) NOT BETWEEN 1 AND 256 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('workflow-revoke',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'workflow.revoke'||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='workflow.revoke' AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF; RETURN old.response_reference; END IF;
 SELECT * INTO v FROM workflow_versions WHERE tenant_id=t AND digest=p->>'digest' FOR UPDATE;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 INSERT INTO workflow_revocations(tenant_id,digest,actor_id,reason) VALUES(t,v.digest,current_principal(),p->>'reason') ON CONFLICT DO NOTHING;
 PERFORM authority_audit('workflow.revoke',key_,p);
 result:=workflow_read('version',v.digest);
 INSERT INTO command_dedup VALUES(t,current_principal(),'workflow.revoke',key_,h,result);
 RETURN result;
END$$;
REVOKE ALL ON FUNCTION workflow_read(text,text),workflow_author_command(text,text,jsonb),workflow_revoke(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workflow_author_command(text,text,jsonb) TO steerarco_authority;
GRANT EXECUTE ON FUNCTION workflow_read(text,text) TO steerarco_api,steerarco_broker;
GRANT EXECUTE ON FUNCTION workflow_revoke(text,jsonb) TO steerarco_api;
INSERT INTO schema_migrations VALUES('031_workflow_publication',now());
COMMIT;
