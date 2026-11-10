-- C3. Durable receipts describe state; they never convey a reusable dispatch
-- right. Only the fresh final broker admission may yield a live local permit,
-- and only after the broker observes this transaction's successful COMMIT.
BEGIN;
SET search_path=steerarco,pg_catalog;

ALTER FUNCTION connected_execution_command(text,text,jsonb)
 RENAME TO connected_execution_command_pre_permits;
REVOKE ALL ON FUNCTION connected_execution_command_pre_permits(text,text,jsonb)
 FROM PUBLIC,steerarco_api,steerarco_broker,steerarco_worker,
      steerarco_recovery,steerarco_writer,steerarco_janitor;

CREATE FUNCTION connected_attempt_admission(key_ text,p jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE
 t uuid:=current_tenant(); actor uuid:=current_principal(); m memberships;
 old command_dedup; h text; result_ jsonb; o operations;
BEGIN
 m:=gate();
 IF m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member')
 THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object'
    OR octet_length(p::text)>2097152 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('connected-command',p);
 -- The same lock as the preserved implementation serializes receipt lookup
 -- against the initial admission, even across independent DB connections.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'connected.attempt'||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor
  AND route='connected.attempt' AND command_key=key_;
 IF FOUND THEN
  IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
  SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=(p->>'operation_id')::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  -- Return current factual status, not the earlier ATTEMPT_STARTED snapshot.
  -- Even a committed attempt with no provider call remains consumed.
  RETURN jsonb_build_object('fresh',false,'operation',to_jsonb(o));
 END IF;
 -- Preserves current gates, ranked ancestor locks, exact bindings, charges,
 -- fence/attempt creation, and attempt_count=0 for connected actions.
 result_:=connected_execution_command_pre_permits('attempt',key_,p);
 -- This marker is not persisted in command_dedup. It is not permission until
 -- COMMIT is definitely acknowledged to the same trusted broker invocation.
 RETURN jsonb_build_object('fresh',true,'operation',result_);
END$$;
REVOKE ALL ON FUNCTION connected_attempt_admission(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION connected_attempt_admission(text,jsonb) TO steerarco_broker;

CREATE FUNCTION connected_execution_command(route_ text,key_ text,p jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
BEGIN
 IF route_='attempt' THEN
  -- Legacy SQL/command callers can consume an attempt (e.g. a crash fixture),
  -- but receive status only. The provider path uses the dedicated admission.
  RETURN connected_attempt_admission(key_,p)->'operation';
 END IF;
 RETURN connected_execution_command_pre_permits(route_,key_,p);
END$$;
REVOKE ALL ON FUNCTION connected_execution_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION connected_execution_command(text,text,jsonb)
 TO steerarco_api,steerarco_broker;

INSERT INTO schema_migrations VALUES('024_dispatch_permits',now());
COMMIT;
