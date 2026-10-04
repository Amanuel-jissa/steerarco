-- Add connected tools to existing immutable execution and accounting records.
-- Historical invoice/report roots and all ledger algorithms remain unchanged.
BEGIN;
SET search_path=steerarco,pg_catalog;
-- Derive resource/data-destination policy footprints from the immutable
-- provider request and trusted connection, never optional agent fields.
CREATE FUNCTION require_connected_scope_manifest(t uuid,r uuid,manifest_ jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE connection_ service_connections;proposal_ jsonb:=manifest_->'scope_proposal';origin_ text;package_ text;payload_ jsonb;dimension_ text;costs_ jsonb;BEGIN
 SELECT * INTO connection_ FROM service_connections WHERE tenant_id=t AND connection_id=(manifest_->>'connection_id')::uuid;
 IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
 origin_:=CASE connection_.service WHEN 'github' THEN 'https://api.github.com' WHEN 'gmail' THEN 'https://gmail.googleapis.com' WHEN 'google_calendar' THEN 'https://www.googleapis.com' END;
 SELECT pkg.name,p.envelope->'payload' INTO package_,payload_ FROM agent_task_bindings b JOIN approved_domain_packages pkg ON pkg.tenant_id=b.tenant_id AND pkg.digest=b.package_digest JOIN agent_task_proposals p ON p.tenant_id=b.tenant_id AND p.proposal_id=b.proposal_id WHERE b.tenant_id=t AND b.root_id=r;
 IF proposal_->>'connection_id' IS DISTINCT FROM connection_.connection_id::text OR proposal_->>'account' IS DISTINCT FROM connection_.account->>'id' OR proposal_->>'package' IS DISTINCT FROM package_ OR proposal_->>'action' IS DISTINCT FROM manifest_->>'action' OR proposal_->'destinations' IS DISTINCT FROM jsonb_build_array(origin_) OR left(manifest_->'provider_request'->>'url',length(origin_)+1) IS DISTINCT FROM origin_||'/' THEN PERFORM fail('CONNECTED_SCOPE_BINDING_MISMATCH'); END IF;
 IF proposal_->>'repository' IS DISTINCT FROM manifest_->'arguments'->>'repository' OR proposal_->>'calendar' IS DISTINCT FROM manifest_->'arguments'->>'calendar_id' THEN PERFORM fail('CONNECTED_SCOPE_BINDING_MISMATCH'); END IF;
 IF connection_.service='gmail' AND proposal_->'recipients' IS DISTINCT FROM payload_->'resources'->'recipients' THEN PERFORM fail('CONNECTED_SCOPE_BINDING_MISMATCH'); END IF;
 dimension_:=CASE WHEN manifest_->>'action'='gmail.messages.send' THEN 'send_ops' WHEN manifest_->>'action' ~ '\.(create|update)$' THEN 'write_ops' ELSE 'read_calls' END;
 costs_:=jsonb_build_object(dimension_,'1','attempt_calls',manifest_->'provider_request'->>'request_count','app_egress_bytes',manifest_->'provider_request'->>'app_egress_bytes_ceiling');
 IF dimension_<>'read_calls' THEN costs_:=costs_||jsonb_build_object('read_calls',manifest_->'provider_request'->>'read_count'); END IF;
 IF proposal_->>'permission' IS DISTINCT FROM (CASE dimension_ WHEN 'send_ops' THEN 'send' WHEN 'write_ops' THEN 'write' ELSE 'read' END) OR proposal_->'costs' IS DISTINCT FROM costs_ THEN PERFORM fail('CONNECTED_SCOPE_BINDING_MISMATCH'); END IF;
END$$;
REVOKE ALL ON FUNCTION require_connected_scope_manifest(uuid,uuid,jsonb) FROM PUBLIC;
ALTER FUNCTION live_gate(operations,boolean) RENAME TO live_gate_pre_connected;
CREATE FUNCTION live_gate(o operations,needs_approval boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE r roots;c jsonb;a approvals;m memberships;manifest_ jsonb:=o.manifest;BEGIN
 IF manifest_->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1' THEN
  PERFORM live_gate_pre_connected(o,needs_approval);RETURN;
 END IF;
 PERFORM require_connected_scope_manifest(o.tenant_id,o.root_id,manifest_);
 PERFORM require_scope_rule_operation(o);
 SELECT * INTO r FROM roots WHERE tenant_id=o.tenant_id AND root_id=o.root_id;
 SELECT body INTO c FROM contract_revisions WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=r.current_revision;
 IF r.lifecycle NOT IN('CONFIRMED','RUNNING','PAUSED_REVIEW') OR r.outcome<>'UNDECIDED' OR r.current_revision<>o.contract_revision OR EXISTS(SELECT FROM tenants WHERE tenant_id=o.tenant_id AND (stopped OR policy_epoch<>o.policy_epoch)) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF clock_timestamp()>=r.deadline OR clock_timestamp()>=o.retry_until THEN PERFORM fail('RETRY_WINDOW_CLOSED'); END IF;
 IF NOT EXISTS(SELECT FROM confirmations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=o.contract_revision) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 IF NOT EXISTS(SELECT FROM scopes WHERE tenant_id=o.tenant_id AND scope_id=o.scope_id AND scope_body @> (c->'scope')) OR EXISTS(SELECT FROM scopes WHERE tenant_id=o.tenant_id AND scope_id IN(SELECT scope_id FROM ancestor_ids(o.tenant_id,o.scope_id)) AND revoked_at IS NOT NULL) THEN PERFORM fail('SCOPE_DENIED'); END IF;
 IF NOT EXISTS(SELECT FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=o.requested_by AND revoked_at IS NULL AND role IN('owner','admin','reviewer','agent') AND entitlement->'client_ids' ? (c->>'client_id')) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF EXISTS(SELECT FROM operations WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND operation_id<>o.operation_id AND mode='FORWARD' AND state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN')) THEN PERFORM fail('ROOT_EFFECT_PENDING'); END IF;
 PERFORM require_active_package(o.tenant_id,o.root_id);
 PERFORM require_service_connection(o.tenant_id,(manifest_->>'connection_id')::uuid,quantity(manifest_->>'connection_revision'),manifest_->>'action',manifest_->'arguments');
 IF NOT EXISTS(SELECT FROM connector_configs WHERE tenant_id=o.tenant_id AND config_digest=o.adapter_config_digest AND enabled) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF needs_approval THEN
  SELECT * INTO a FROM approvals WHERE tenant_id=o.tenant_id AND operation_id=o.operation_id AND decision='APPROVE';
  IF NOT FOUND THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
  IF a.binding_digest<>o.binding_digest OR a.policy_epoch<>o.policy_epoch THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  SELECT * INTO m FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=a.actor_id AND principal_kind='HUMAN' AND role IN('owner','admin','reviewer') AND revoked_at IS NULL AND revision=a.entitlement_revision AND entitlement->'client_ids' ? (c->>'client_id') ORDER BY role LIMIT 1 FOR SHARE;
  IF NOT FOUND THEN PERFORM fail('APPROVAL_REVOKED'); END IF;
  IF (o.state IN('PROPOSED','RESERVED') AND clock_timestamp()>=a.commit_before) OR clock_timestamp()>=a.retry_until THEN PERFORM fail('APPROVAL_EXPIRED'); END IF;
 END IF;
END$$;
REVOKE ALL ON FUNCTION live_gate_pre_connected(operations,boolean),live_gate(operations,boolean) FROM PUBLIC;

CREATE FUNCTION connected_execution_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;h text;old command_dedup;response jsonb;root_ roots;c jsonb;r uuid;s uuid;x jsonb;o operations;id uuid;review uuid;ticket uuid;pkg approved_domain_packages;bound agent_task_bindings;dimension_ text;count_ bigint;manifest_ jsonb;stopped_ boolean:=false;BEGIN
 m:=gate();
 IF route_ NOT IN('attempt','finish','recover','reconcile_read') AND NOT pg_has_role(session_user,'steerarco_api','member') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF route_ IN('attempt','finish','recover','reconcile_read') AND (m.principal_kind<>'SERVICE' OR NOT pg_has_role(session_user,'steerarco_broker','member')) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p)<>'object' OR octet_length(p::text)>2097152 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 h:=kernel_semantic_digest('connected-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'connected.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='connected.'||route_ AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;IF route_='reconcile_read' THEN RETURN old.response_reference||jsonb_build_object('admitted',false);END IF;RETURN old.response_reference;END IF;
 IF route_='prepare' THEN
  r:=(p->>'root_id')::uuid;s:=agent_active_scope(t,r);
  IF p->>'scope_id' IS DISTINCT FROM s::text THEN PERFORM fail('SCOPE_DENIED'); END IF;
  SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=r;
  SELECT body INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=r AND revision=root_.current_revision;
  SELECT * INTO bound FROM agent_task_bindings WHERE tenant_id=t AND root_id=r;
  SELECT * INTO pkg FROM approved_domain_packages WHERE tenant_id=t AND digest=bound.package_digest;
  IF pkg.name NOT IN('issue_triage','service_workflow') OR pkg.version<>'1' THEN PERFORM fail('UNREGISTERED_DOMAIN_PACKAGE'); END IF;
  IF jsonb_typeof(p->'actions')<>'array' OR jsonb_array_length(p->'actions') NOT BETWEEN 1 AND 4 THEN PERFORM fail('MULTI_ACTION_LIMIT'); END IF;
  count_:=jsonb_array_length(p->'actions');
  IF count_<>jsonb_array_length((SELECT envelope->'payload'->'intents' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id)) THEN PERFORM fail('CONFIRMED_ACTION_COUNT_EXCEEDED'); END IF;
  response:='[]'::jsonb;
  FOR x IN SELECT * FROM jsonb_array_elements(p->'actions') LOOP
   id:=(x->>'operation_id')::uuid;manifest_:=x->'manifest';
   IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND operation_id=id) THEN
    SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=id;
    IF o.binding_digest<>x->>'binding_digest' THEN PERFORM fail('CHANGED_CONTENT_REQUIRES_NEW_TASK'); END IF;
    response:=response||jsonb_build_array(to_jsonb(o));CONTINUE;
   END IF;
   IF manifest_->>'schema_version'<>'steerarco.connected_action/1' OR manifest_->>'tenant_id' IS DISTINCT FROM t::text OR manifest_->>'root_id' IS DISTINCT FROM r::text OR quantity(manifest_->>'action_count')<>count_ THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   IF NOT(root_.allowed_slots @> ARRAY[x->>'slot_name']) OR x->>'slot_name'<>'connected-'||(manifest_->>'index') OR quantity(manifest_->>'index')>=count_ THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF NOT EXISTS(SELECT FROM jsonb_array_elements(pkg.manifest->'actions') a WHERE a->'action'=x->'binding'->'action' AND a=x->'plan'->'action') OR NOT(c->'scope'->'allowed_actions' @> jsonb_build_array(x->'binding'->'action')) OR manifest_->>'action' IS DISTINCT FROM x->'binding'->'action'->>'name' THEN PERFORM fail('UNREGISTERED_TOOL_OR_ARGUMENTS'); END IF;
   IF (SELECT envelope->'payload'->>'repository' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id) IS DISTINCT FROM manifest_->'arguments'->>'repository' OR (SELECT envelope->'payload'->>'connection_id' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id) IS DISTINCT FROM manifest_->>'connection_id' OR (SELECT envelope->'payload'->>'connection_revision' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id) IS DISTINCT FROM manifest_->>'connection_revision' THEN PERFORM fail('RESOURCE_OUTSIDE_CONFIRMED_SCOPE'); END IF;
   IF pkg.name='service_workflow' THEN
    IF manifest_ ? 'calendar_id' OR (manifest_->'arguments' ? 'calendar_id' AND NOT ((SELECT envelope->'payload'->'resources'->'calendars' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id) ? (manifest_->'arguments'->>'calendar_id'))) OR (manifest_->'arguments' ? 'recipients' AND NOT ((SELECT envelope->'payload'->'resources'->'recipients' FROM agent_task_proposals WHERE tenant_id=t AND proposal_id=bound.proposal_id) @> (manifest_->'arguments'->'recipients'))) THEN PERFORM fail('RESOURCE_OUTSIDE_CONFIRMED_SCOPE'); END IF;
   END IF;
   PERFORM require_service_connection(t,(manifest_->>'connection_id')::uuid,quantity(manifest_->>'connection_revision'),manifest_->>'action',manifest_->'arguments');
   PERFORM require_connected_scope_manifest(t,r,manifest_);
   IF x->'binding'->>'tenant_id' IS DISTINCT FROM t::text OR x->'binding'->>'root_id' IS DISTINCT FROM r::text OR x->'binding'->>'scope_id' IS DISTINCT FROM s::text OR x->'binding'->>'operation_id' IS DISTINCT FROM id::text OR x->'binding'->>'node_id' IS DISTINCT FROM x->>'node_id' OR x->'binding'->>'effect_slot' IS DISTINCT FROM x->>'slot_name' OR x->'binding'->>'mode'<>'FORWARD' OR x->'binding'->>'generation'<>'1' OR x->'binding'->>'action' IS NULL THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   IF kernel_semantic_digest('operation-binding',x->'binding') IS DISTINCT FROM x->>'binding_digest' OR kernel_semantic_digest('connected-manifest',manifest_) IS DISTINCT FROM x->'binding'->>'manifest_digest' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   IF x->'binding'->>'payload' IS NULL OR x->'binding'->'payload'->>'blob_id' IS DISTINCT FROM x->>'payload_resource_id' OR x->'binding'->'payload'->>'byte_length' IS DISTINCT FROM x->>'request_bytes' OR x->'binding'->>'adapter_config_digest' IS DISTINCT FROM x->>'adapter_config_digest' OR x->'binding'->>'request_digest' IS DISTINCT FROM x->>'request_digest' OR x->'binding'->>'provider_key' IS DISTINCT FROM x->>'provider_key' THEN PERFORM fail('OPERATION_HASH_MISMATCH'); END IF;
   IF kernel_semantic_digest('connected-request',jsonb_build_object('connection_id',manifest_->>'connection_id','connection_revision',manifest_->>'connection_revision','action',manifest_->>'action','body_sha256',x->'binding'->'payload'->>'sha256','provider_request_digest',kernel_semantic_digest('provider-request',manifest_->'provider_request'))) IS DISTINCT FROM x->>'request_digest' THEN PERFORM fail('REQUEST_DIGEST_MISMATCH'); END IF;
   IF quantity(x->>'policy_epoch')<>(SELECT policy_epoch FROM tenants WHERE tenant_id=t) OR quantity(x->>'contract_revision')<>root_.current_revision OR x->'plan'->'ir'->>'contract_digest' IS DISTINCT FROM bound.contract_digest::text OR (x->>'retry_until')::timestamptz<>root_.deadline THEN PERFORM fail('VERSION_CHANGED'); END IF;
   PERFORM 1 FROM dependency_resources WHERE tenant_id=t AND resource_id=(x->>'payload_resource_id')::uuid AND state='LIVE' AND verified_at IS NOT NULL AND digest=x->'binding'->'payload'->>'sha256' AND byte_length=quantity(x->>'request_bytes') FOR UPDATE;
   IF NOT FOUND THEN PERFORM fail('DEPENDENCY_UNAVAILABLE'); END IF;
   INSERT INTO connector_configs VALUES(t,(manifest_->>'connection_id')::uuid,quantity(manifest_->>'connection_revision'),x->>'adapter_config_digest',x->>'adapter_digest',jsonb_build_object('safe_ambiguity_replay',false),'service-connection:'||(manifest_->>'connection_id'),true) ON CONFLICT DO NOTHING;
   INSERT INTO effect_slots VALUES(t,r,x->>'slot_name',1);
   INSERT INTO operations(tenant_id,root_id,scope_id,operation_id,mode,slot_name,generation,node_id,action_digest,contract_revision,plan_revision,policy_epoch,request_digest,binding_digest,payload_resource_id,adapter_config_digest,provider_key,state,retry_until,binding,manifest,plan,source_versions,request_bytes,requested_by)
   VALUES(t,r,s,id,'FORWARD',x->>'slot_name',1,(x->>'node_id')::uuid,x->>'action_digest',quantity(x->>'contract_revision'),quantity(x->>'plan_revision'),quantity(x->>'policy_epoch'),x->>'request_digest',x->>'binding_digest',(x->>'payload_resource_id')::uuid,x->>'adapter_config_digest',x->>'provider_key','PROPOSED',(x->>'retry_until')::timestamptz,x->'binding',manifest_,x->'plan',jsonb_build_object('client_id',c->>'client_id','contact_id',c->>'contact_id','scope_policy_binding',manifest_->'policy_binding','scope_proposal',manifest_->'scope_proposal'),quantity(x->>'request_bytes'),actor) RETURNING * INTO o;
   PERFORM persist_fixed_plan(t,id,x||jsonb_build_object('root_id',r::text));
   INSERT INTO dependency_pins VALUES(t,gen_random_uuid(),o.payload_resource_id,id,NULL,true);
   review:=(x->>'review_id')::uuid;INSERT INTO review_challenges VALUES(t,review,id,o.binding_digest,x->>'nonce_digest',least(clock_timestamp()+interval '15 minutes',root_.deadline));
   PERFORM append_event(t,r,'connected.action_proposed',jsonb_build_object('operation_id',id,'action',manifest_->>'action','index',manifest_->>'index'));
   response:=response||jsonb_build_array(to_jsonb(o));
  END LOOP;
  response:=jsonb_build_object('root_id',r,'operations',response,'status','WAITING_REVIEW');
 ELSE
  id:=(p->>'operation_id')::uuid;SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=id;
  IF NOT FOUND OR o.manifest->>'schema_version' IS DISTINCT FROM 'steerarco.connected_action/1' THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,o.root_id,o.scope_id);SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=id FOR UPDATE;
  IF route_ NOT IN('attempt','finish','recover','reconcile_read') AND NOT can_read_operation(id) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF route_='reserve' THEN
   PERFORM live_gate(o);PERFORM record_fixed_validation(t,id,p->'validation_report',true);
   IF p->>'binding_digest' IS DISTINCT FROM o.binding_digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
   IF o.state='PROPOSED' THEN
    dimension_:=CASE WHEN o.manifest->>'action'='gmail.messages.send' THEN 'send_ops' WHEN o.manifest->>'action' ~ '\.(create|update)$' THEN 'write_ops' ELSE 'read_calls' END;
    UPDATE node_executions SET state='READY',reason_code=NULL WHERE tenant_id=t AND operation_id=id;
    UPDATE node_executions SET state='AUTHORIZING' WHERE tenant_id=t AND operation_id=id;
    PERFORM ledger_hold(t,o.root_id,o.scope_id,id,NULL,dimension_,1);
    UPDATE operations SET state='RESERVED' WHERE tenant_id=t AND operation_id=id;
    ticket:=gen_random_uuid();INSERT INTO tickets VALUES(t,ticket,id,encode(sha256(convert_to(ticket::text,'UTF8')),'hex'),clock_timestamp()+interval '30 seconds','UNUSED');
    PERFORM append_event(t,o.root_id,'reservation.held',jsonb_build_object('operation_id',id,'dimension',dimension_));
   ELSE SELECT ticket_id INTO ticket FROM tickets WHERE tenant_id=t AND operation_id=id AND state='UNUSED';END IF;
   SELECT to_jsonb(x_)||jsonb_build_object('ticket_id',ticket) INTO response FROM operations x_ WHERE tenant_id=t AND operation_id=id;
  ELSIF route_='renew_ticket' THEN
   IF o.state<>'RESERVED' OR o.attempt_count<>0 OR p->>'binding_digest' IS DISTINCT FROM o.binding_digest THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM live_gate(o);
   IF NOT EXISTS(SELECT FROM reservations WHERE tenant_id=t AND operation_id=id AND state='HELD') THEN PERFORM fail('RECOVERY_HOLD_MISSING'); END IF;
   SELECT ticket_id INTO ticket FROM tickets WHERE tenant_id=t AND operation_id=id AND state='UNUSED' AND expires_at>clock_timestamp();
   IF ticket IS NULL THEN
    UPDATE tickets SET state='REVOKED' WHERE tenant_id=t AND operation_id=id AND state='UNUSED';
    ticket:=gen_random_uuid();INSERT INTO tickets VALUES(t,ticket,id,encode(sha256(convert_to(ticket::text,'UTF8')),'hex'),clock_timestamp()+interval '30 seconds','UNUSED');
    PERFORM append_event(t,o.root_id,'connected.reservation_resumed',jsonb_build_object('operation_id',id));
   END IF;
   response:=jsonb_build_object('operation_id',id,'ticket_id',ticket);
  ELSIF route_='reconcile_read' THEN
   IF o.state NOT IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN') OR o.attempt_count<1 THEN PERFORM fail('RECONCILIATION_DENIED'); END IF;
   IF (SELECT count(*) FROM events WHERE tenant_id=t AND root_id=o.root_id AND kind='connected.reconciliation_admitted' AND body->>'operation_id'=id::text)>=3 THEN PERFORM fail('RECONCILIATION_LIMIT'); END IF;
   -- This permits one bounded observation of an already started operation even
   -- after local connection revocation/cancellation. It grants no forward task,
   -- ticket or mutating replay and spends the original ancestor accounting.
   PERFORM ledger_charge(t,o.scope_id,'read_calls',1);
   PERFORM ledger_charge(t,o.scope_id,'attempt_calls',1);
   PERFORM ledger_charge(t,o.scope_id,'app_egress_bytes',quantity(o.manifest->'provider_request'->>'request_bytes_ceiling'));
   PERFORM append_event(t,o.root_id,'connected.reconciliation_admitted',jsonb_build_object('operation_id',id));
   response:=jsonb_build_object('operation_id',id,'admitted',true);
  ELSIF route_ IN('approve','commit','attempt','finish','recover','cancel_operation') THEN
   IF route_='attempt' AND (o.state<>'DISPATCH_COMMITTED' OR o.attempt_count<>0) THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
   IF route_='attempt' THEN
    -- Trusted preflight/readback are real calls and consume the same ancestors.
    IF o.manifest->'provider_request'->>'schema_version' IS DISTINCT FROM 'steerarco.provider_request/1' OR quantity(o.manifest->'provider_request'->>'request_count') NOT BETWEEN 1 AND 3 OR quantity(o.manifest->'provider_request'->>'read_count') NOT BETWEEN 1 AND 2 OR quantity(o.manifest->'provider_request'->>'app_egress_bytes_ceiling')<o.request_bytes THEN PERFORM fail('INVALID_PROVIDER_REQUEST'); END IF;
    count_:=quantity(o.manifest->'provider_request'->>'read_count')-CASE WHEN o.manifest->>'action' ~ '\.(get|list)$' THEN 1 ELSE 0 END;
    PERFORM ledger_charge(t,o.scope_id,'read_calls',count_);
    PERFORM ledger_charge(t,o.scope_id,'attempt_calls',quantity(o.manifest->'provider_request'->>'request_count')-1);
    PERFORM ledger_charge(t,o.scope_id,'app_egress_bytes',quantity(o.manifest->'provider_request'->>'app_egress_bytes_ceiling')-o.request_bytes);
   END IF;
   IF route_='commit' AND EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND quantity(manifest->>'index')<quantity(o.manifest->>'index') AND manifest->>'schema_version'='steerarco.connected_action/1' AND state<>'SUCCEEDED') THEN PERFORM fail('PREVIOUS_ACTION_UNVERIFIED'); END IF;
   SELECT outcome='CANCELLED' OR lifecycle='STOP_REQUESTED' INTO stopped_ FROM roots WHERE tenant_id=t AND root_id=o.root_id;
   response:=kernel_command_pre_connected(route_,'cx-'||encode(sha256(convert_to(key_,'UTF8')),'hex'),p);
   IF route_='finish' THEN
    SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=o.root_id;
    -- Never replace a newer cancellation/stop. Kernel settles this operation;
    -- only the connected package aggregate decides whether its whole goal holds.
    IF NOT stopped_ AND root_.outcome<>'CANCELLED' AND root_.lifecycle<>'STOP_REQUESTED' THEN
     IF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND state IN('ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')) THEN UPDATE roots SET lifecycle='RUNNING',outcome='UNDECIDED' WHERE tenant_id=t AND root_id=o.root_id;
     ELSIF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND state IN('FAILED_NO_EFFECT','CANCELLED_NO_ATTEMPT')) THEN UPDATE roots SET lifecycle='QUIESCENT',outcome='FAILED' WHERE tenant_id=t AND root_id=o.root_id;
     ELSIF EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=o.root_id AND state<>'SUCCEEDED') THEN UPDATE roots SET lifecycle='RUNNING',outcome='UNDECIDED' WHERE tenant_id=t AND root_id=o.root_id;
     ELSE PERFORM append_event(t,o.root_id,'task.goal_verified',jsonb_build_object('receipt','CONNECTED_PROVIDER_VERIFIED'));END IF;
    ELSE UPDATE roots SET lifecycle='STOP_REQUESTED',outcome='CANCELLED' WHERE tenant_id=t AND root_id=o.root_id; END IF;
   END IF;
  ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
 END IF;
 INSERT INTO command_dedup VALUES(t,actor,'connected.'||route_,key_,h,response);RETURN response;
END$$;
REVOKE ALL ON FUNCTION connected_execution_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION connected_execution_command(text,text,jsonb) TO steerarco_api,steerarco_broker;
-- Preserve the old algorithms byte-for-byte apart from their PL/pgSQL block
-- qualifier. Every caller of the public kernel entry now gets correct connected
-- reservations/aggregate outcomes; selecting a legacy route cannot bypass them.
ALTER FUNCTION kernel_command(text,text,jsonb) RENAME TO kernel_command_pre_connected;
DO $$DECLARE source_ text;BEGIN
 SELECT pg_get_functiondef('steerarco.kernel_command_pre_connected(text,text,jsonb)'::regprocedure) INTO source_;
 source_:=replace(source_,'kernel_command.route','kernel_command_pre_connected.route');
 source_:=replace(source_,'kernel_command.command_key','kernel_command_pre_connected.command_key');
 EXECUTE source_;
END$$;
CREATE FUNCTION kernel_command(route text,command_key text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF p ? 'operation_id' AND route IN('approve','reserve','commit','attempt','finish','recover','cancel_operation','replay') AND EXISTS(SELECT FROM operations WHERE tenant_id=current_tenant() AND operation_id=(p->>'operation_id')::uuid AND manifest->>'schema_version'='steerarco.connected_action/1') THEN
  IF route='replay' THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
  RETURN connected_execution_command(route,command_key,p);
 END IF;
 RETURN kernel_command_pre_connected(route,command_key,p);
END$$;
REVOKE ALL ON FUNCTION kernel_command_pre_connected(text,text,jsonb),kernel_command(text,text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION kernel_command_pre_connected(text,text,jsonb) FROM steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
GRANT EXECUTE ON FUNCTION kernel_command(text,text,jsonb) TO steerarco_api,steerarco_worker,steerarco_broker,steerarco_recovery,steerarco_writer;
INSERT INTO schema_migrations VALUES('019_connected_execution',now());
COMMIT;
