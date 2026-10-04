-- Read existing immutable execution history without reopening forward authority.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE FUNCTION package_execution_history(r uuid) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR NOT can_read_root(r) THEN
  PERFORM fail('POLICY_DENIED');
 END IF;
 SELECT coalesce(jsonb_agg(p.plan->'compiled_ir' ORDER BY p.created_at,p.operation_id),'[]'::jsonb)
 INTO result FROM agent_execution_plans p JOIN operations o
 ON o.tenant_id=p.tenant_id AND o.operation_id=p.operation_id
 WHERE p.tenant_id=current_tenant() AND p.root_id=r AND o.root_id=r
 AND o.binding_digest=p.binding_digest AND p.plan ? 'compiled_ir';
 RETURN jsonb_build_object('plans',result);
END $$;
REVOKE ALL ON FUNCTION package_execution_history(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION package_execution_history(uuid) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('021_execution_history');
COMMIT;
