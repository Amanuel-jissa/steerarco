-- Strengthen read-side visibility and expose persisted trusted evidence.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE FUNCTION can_read_resource(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
 SELECT EXISTS(SELECT FROM memberships WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND revoked_at IS NULL AND principal_kind='SERVICE' AND role='service')
 OR EXISTS(SELECT FROM operations WHERE tenant_id=current_tenant() AND payload_resource_id=id AND can_read_root(root_id))
 OR EXISTS(SELECT FROM dependency_pins p JOIN operations o ON(p.tenant_id=o.tenant_id AND p.operation_id=o.operation_id) WHERE p.tenant_id=current_tenant() AND p.resource_id=id AND can_read_root(o.root_id))
 OR EXISTS(SELECT FROM dependency_pins p JOIN obligations o ON(p.tenant_id=o.tenant_id AND p.obligation_id=o.obligation_id) WHERE p.tenant_id=current_tenant() AND p.resource_id=id AND can_read_root(o.root_id))
 OR EXISTS(SELECT FROM versions v JOIN documents d USING(tenant_id,document_id) WHERE v.tenant_id=current_tenant() AND v.blob_resource_id=id AND can_read_client(d.client_id))
$$;
CREATE FUNCTION can_read_evidence(id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
 SELECT EXISTS(SELECT FROM operations WHERE tenant_id=current_tenant() AND manifest->'label'->'provenance' ? id::text AND can_read_root(root_id))
$$;
ALTER POLICY tenant_rows ON evidence USING(tenant_id=current_tenant() AND can_read() AND can_read_evidence(evidence_id));
ALTER POLICY tenant_rows ON dependency_resources USING(tenant_id=current_tenant() AND can_read() AND can_read_resource(resource_id));
ALTER POLICY tenant_rows ON dependency_pins USING(tenant_id=current_tenant() AND can_read() AND can_read_resource(resource_id));
ALTER POLICY tenant_rows ON versions USING(tenant_id=current_tenant() AND can_read() AND EXISTS(SELECT FROM documents d WHERE d.tenant_id=versions.tenant_id AND d.document_id=versions.document_id AND can_read_client(d.client_id)));
ALTER POLICY tenant_rows ON outbox USING(tenant_id=current_tenant() AND can_read() AND EXISTS(SELECT FROM events e WHERE e.tenant_id=outbox.tenant_id AND e.event_id=outbox.event_id AND can_read_root(e.root_id)));
REVOKE ALL ON FUNCTION can_read_resource(uuid),can_read_evidence(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION can_read_resource(uuid),can_read_evidence(uuid) TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery;
GRANT SELECT ON evidence TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery;
INSERT INTO schema_migrations(version) VALUES('005_read_projections');
COMMIT;
