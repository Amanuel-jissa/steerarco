-- Keep the complete endpoint envelope identity before any server-side lowering.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE api_requests(
 tenant_id uuid NOT NULL REFERENCES tenants,principal_id uuid NOT NULL,route text NOT NULL,
 command_key text NOT NULL,wire_digest digest256 NOT NULL,response_reference jsonb,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,principal_id,route,command_key));
ALTER TABLE api_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_requests FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON api_requests USING(tenant_id=current_tenant() AND principal_id=current_principal() AND can_read());
CREATE FUNCTION record_api_request(route_ text,key_ text,digest_ text,result_ jsonb DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog AS $$
DECLARE previous api_requests;m memberships;BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin','reviewer','agent') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ !~ '^[!-~]{1,128}$' OR length(route_)>256 OR digest_ !~ '^[0-9a-f]{64}$' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('api:'||current_tenant()::text||current_principal()::text||route_||key_,0));
 SELECT * INTO previous FROM api_requests WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route=route_ AND command_key=key_ FOR UPDATE;
 IF FOUND THEN
  IF previous.wire_digest<>digest_ THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  IF previous.response_reference IS NOT NULL THEN RETURN previous.response_reference; END IF;
  IF result_ IS NOT NULL THEN UPDATE api_requests SET response_reference=result_ WHERE tenant_id=current_tenant() AND principal_id=current_principal() AND route=route_ AND command_key=key_;END IF;
 ELSE INSERT INTO api_requests(tenant_id,principal_id,route,command_key,wire_digest,response_reference) VALUES(current_tenant(),current_principal(),route_,key_,digest_,result_);
 END IF;
 RETURN result_;
END $$;
REVOKE ALL ON api_requests FROM PUBLIC;
REVOKE ALL ON FUNCTION record_api_request(text,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION record_api_request(text,text,text,jsonb) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('010_api_command_identity');
COMMIT;
