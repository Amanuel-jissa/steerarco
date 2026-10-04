-- Read-only startup receipt query; no secrets or identity tokens.
SELECT json_build_object(
 'server_version',current_setting('server_version'),
 'recorded_migration_count',(SELECT count(*) FROM steerarco.schema_migrations),
 'recorded_migrations',(SELECT json_agg(version ORDER BY version) FROM steerarco.schema_migrations),
 'structural_001_applied',to_regclass('steerarco.tenants') IS NOT NULL,
 'tenant_count',(SELECT count(*) FROM steerarco.tenants),
 'membership_kinds',(SELECT json_agg(principal_kind ORDER BY principal_kind) FROM steerarco.memberships),
 'root_count',(SELECT count(*) FROM steerarco.roots),
 'operation_count',(SELECT count(*) FROM steerarco.operations),
 'connection_count',(SELECT count(*) FROM steerarco.service_connections),
 'all_live_connectors_disabled',(SELECT bool_and(body->>'live_connectors'='false') FROM steerarco.policy_versions),
 'restricted_live_roles',(SELECT bool_and(NOT rolsuper AND NOT rolbypassrls) FROM pg_roles WHERE rolname IN('live_api','live_broker','live_writer','live_janitor'))
);
