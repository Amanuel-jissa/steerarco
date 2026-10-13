-- Operators see agent task proposals waiting for them, newest first, instead of
-- copying proposal IDs from the agent's terminal. Read-only: the same tenant
-- owner/admin who may already inspect and accept each proposal by ID (014
-- package_registry_read 'proposal') may list them.
--
-- A task envelope names the tenant's internal client/contact scope anchor. An
-- agent cannot read contacts (no client entitlement before delegation), so
-- operators copied these IDs into prompts. agent_scope_anchors() returns only
-- the two opaque IDs -- never mailbox or name -- and only to an agent the
-- operator listed in the current Scope & Rules, for anchors a tenant owner/admin
-- is entitled to (the people who can accept the proposal). Knowing an ID grants
-- nothing: acceptance, confirmation and approval are unchanged.
-- No authority is widened and no applied migration is edited.
BEGIN;
CREATE FUNCTION package_registry_proposals(limit_ integer DEFAULT 10) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;t uuid:=current_tenant();result jsonb;BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
   'proposal_id',x.proposal_id,'proposer_id',x.proposer_id,'package_digest',x.package_digest,
   'envelope',x.envelope,'envelope_digest',x.envelope_digest,'created_at',x.created_at,
   'state',CASE WHEN x.root_id IS NULL THEN 'WAITING_REVIEW' ELSE 'BOUND' END,'root_id',x.root_id)
   ORDER BY x.created_at DESC,x.proposal_id),'[]') INTO result
 FROM(SELECT p.proposal_id,p.proposer_id,p.package_digest,p.envelope,p.envelope_digest,p.created_at,b.root_id
      FROM agent_task_proposals p LEFT JOIN agent_task_bindings b ON b.tenant_id=p.tenant_id AND b.proposal_id=p.proposal_id
      WHERE p.tenant_id=t ORDER BY p.created_at DESC,p.proposal_id LIMIT least(greatest(coalesce(limit_,10),1),20)) x;
 RETURN result;
END$$;
REVOKE ALL ON FUNCTION package_registry_proposals(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION package_registry_proposals(integer) TO steerarco_api;

CREATE FUNCTION agent_scope_anchors() RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE m memberships;t uuid:=current_tenant();rules jsonb;result jsonb;BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF m.principal_kind='HUMAN' AND m.role IN('owner','admin') THEN
  SELECT coalesce(jsonb_agg(jsonb_build_object('client_id',x.client_id,'contact_id',x.contact_id) ORDER BY x.client_id,x.contact_id),'[]') INTO result
  FROM(SELECT c.client_id,c.contact_id FROM contacts c WHERE c.tenant_id=t AND m.entitlement->'client_ids' ? c.client_id::text
       ORDER BY c.client_id,c.contact_id LIMIT 20) x;
 ELSIF m.principal_kind='AGENT' AND m.role='agent' THEN
  SELECT v.body->'scope_rules' INTO rules FROM policy_versions v JOIN tenants q ON q.tenant_id=v.tenant_id AND q.policy_epoch=v.epoch WHERE q.tenant_id=t;
  IF jsonb_typeof(rules->'agents') IS DISTINCT FROM 'array' OR NOT (rules->'agents') ? current_principal()::text THEN RETURN '[]'::jsonb; END IF;
  SELECT coalesce(jsonb_agg(jsonb_build_object('client_id',x.client_id,'contact_id',x.contact_id) ORDER BY x.client_id,x.contact_id),'[]') INTO result
  FROM(SELECT c.client_id,c.contact_id FROM contacts c WHERE c.tenant_id=t AND EXISTS(
        SELECT FROM memberships h WHERE h.tenant_id=t AND h.principal_kind='HUMAN' AND h.role IN('owner','admin')
        AND h.revoked_at IS NULL AND h.entitlement->'client_ids' ? c.client_id::text)
       ORDER BY c.client_id,c.contact_id LIMIT 20) x;
 ELSE PERFORM fail('POLICY_DENIED'); END IF;
 RETURN result;
END$$;
REVOKE ALL ON FUNCTION agent_scope_anchors() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_scope_anchors() TO steerarco_api;

INSERT INTO schema_migrations(version) VALUES('023_operator_proposal_list');
COMMIT;
