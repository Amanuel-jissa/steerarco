-- Operator-provisioned issuer/subject binding. JWT role claims have no authority.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE oidc_identities (
 issuer text NOT NULL CHECK(length(issuer) BETWEEN 1 AND 2048),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 512),
 tenant_id uuid NOT NULL REFERENCES tenants,
 principal_id uuid NOT NULL,
 display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 128),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(issuer,subject)
);
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON oidc_identities
 FOR EACH ROW EXECUTE FUNCTION immutable_row();
REVOKE ALL ON oidc_identities FROM PUBLIC,steerarco_api,steerarco_broker,steerarco_worker;
CREATE FUNCTION resolve_oidc_identity(p_issuer text,p_subject text) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE i oidc_identities;
BEGIN
 SELECT * INTO i FROM oidc_identities WHERE issuer=p_issuer AND subject=p_subject;
 -- Fixture tenant identities remain fixtures even if a membership flag is
 -- accidentally omitted or removed by an administrator. JWT claims cannot
 -- promote them into a live operator.
 IF NOT FOUND OR i.tenant_id IN('99da97d6-dc99-5438-ab1c-6ca99eba6d69'::uuid,
   'e6a3b9cd-3539-5cd0-89a8-fa84877deffd'::uuid)
   OR NOT EXISTS(SELECT FROM memberships m WHERE m.tenant_id=i.tenant_id
   AND m.principal_id=i.principal_id AND m.principal_kind='HUMAN'
   AND m.role IN('owner','admin','reviewer','viewer') AND m.revoked_at IS NULL
   AND NOT coalesce((m.entitlement->>'fixture_only')::boolean,false)) THEN
   PERFORM fail('UNAUTHENTICATED');
 END IF;
 RETURN jsonb_build_object('tenant_id',i.tenant_id,'principal_id',i.principal_id,
   'name',i.display_name,'kind','HUMAN');
END $$;
REVOKE ALL ON FUNCTION resolve_oidc_identity(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_oidc_identity(text,text) TO steerarco_api;
INSERT INTO schema_migrations(version) VALUES('020_live_authentication');
COMMIT;
