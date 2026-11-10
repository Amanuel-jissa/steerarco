-- Authenticated event ingress is evidence data, never financial truth or authority.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE external_test_events (
 tenant_id uuid NOT NULL, account text NOT NULL, event_id text NOT NULL,
 event_type text NOT NULL, refund_id text NOT NULL, provider_created bigint NOT NULL,
 raw_digest digest256 NOT NULL, conflicted boolean NOT NULL DEFAULT false,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,account,event_id));
CREATE TABLE external_test_event_conflicts (
 tenant_id uuid NOT NULL, account text NOT NULL, event_id text NOT NULL, raw_digest digest256 NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(tenant_id,account,event_id,raw_digest),
 FOREIGN KEY(tenant_id,account,event_id) REFERENCES external_test_events);
ALTER TABLE external_test_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE external_test_event_conflicts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON external_test_events,external_test_event_conflicts FROM PUBLIC;
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON external_test_event_conflicts FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE FUNCTION external_test_event_record(p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE old external_test_events; status_ text:='RECORDED';BEGIN
 PERFORM bundle_broker();
 IF NOT p ?& ARRAY['account','event_id','event_type','refund_id','provider_created','raw_digest']
  OR (p-ARRAY['account','event_id','event_type','refund_id','provider_created','raw_digest'])<>'{}'
  OR p->>'account' !~ '^acct_[A-Za-z0-9]{1,128}$' OR p->>'event_id' !~ '^evt_[A-Za-z0-9]{1,128}$'
  OR p->>'refund_id' !~ '^re_[A-Za-z0-9]{1,128}$' OR p->>'raw_digest' !~ '^[0-9a-f]{64}$'
  OR p->>'event_type' NOT IN('refund.updated','refund.failed','charge.refund.updated') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(current_tenant()::text||(p->>'account')||(p->>'event_id'),0));
 SELECT * INTO old FROM external_test_events WHERE tenant_id=current_tenant() AND account=p->>'account' AND event_id=p->>'event_id' FOR UPDATE;
 IF FOUND THEN
  status_:=CASE WHEN old.raw_digest=p->>'raw_digest' AND NOT old.conflicted THEN 'DUPLICATE' ELSE 'CONFLICT' END;
  IF old.raw_digest<>p->>'raw_digest' THEN
   INSERT INTO external_test_event_conflicts(tenant_id,account,event_id,raw_digest)
    VALUES(current_tenant(),p->>'account',p->>'event_id',p->>'raw_digest') ON CONFLICT DO NOTHING;
   UPDATE external_test_events SET conflicted=true WHERE tenant_id=current_tenant() AND account=p->>'account' AND event_id=p->>'event_id';
  END IF;
 ELSE INSERT INTO external_test_events(tenant_id,account,event_id,event_type,refund_id,provider_created,raw_digest)
  VALUES(current_tenant(),p->>'account',p->>'event_id',p->>'event_type',p->>'refund_id',quantity(p->>'provider_created'),p->>'raw_digest'); END IF;
 RETURN jsonb_build_object('schema_version','steerarco.external_event/1','event_id',p->>'event_id','status',status_,
  'profile','EXTERNAL_TEST_UNQUALIFIED','dispatch_permit',false,'authoritative_fact',false);
END$$;
REVOKE ALL ON FUNCTION external_test_event_record(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION external_test_event_record(jsonb) TO steerarco_broker;
INSERT INTO schema_migrations VALUES('038_external_event_inbox',now());
COMMIT;
