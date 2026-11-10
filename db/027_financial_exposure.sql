-- C6: currency windows and cross-window exposure are separate from logical effects.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE TABLE currency_catalog(currency text PRIMARY KEY, exponent smallint NOT NULL CHECK(exponent BETWEEN 0 AND 3));
INSERT INTO currency_catalog VALUES('USD',2),('JPY',0),('KWD',3);
CREATE TABLE financial_limits (
 tenant_id uuid NOT NULL REFERENCES tenants, dimension_key text NOT NULL, currency text NOT NULL REFERENCES currency_catalog,
 liability_ceiling bigint NOT NULL CHECK(liability_ceiling>=0), liability bigint NOT NULL DEFAULT 0 CHECK(liability>=0),
 PRIMARY KEY(tenant_id,dimension_key,currency), CHECK(liability<=liability_ceiling));
CREATE TABLE financial_windows (
 tenant_id uuid NOT NULL, dimension_key text NOT NULL, currency text NOT NULL, window_id text NOT NULL,
 approved bigint NOT NULL CHECK(approved>=0), spent bigint NOT NULL DEFAULT 0 CHECK(spent>=0), held bigint NOT NULL DEFAULT 0 CHECK(held>=0),
 starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL, timezone text NOT NULL CHECK(timezone='UTC'),
 recurrence text NOT NULL CHECK(recurrence='FIXED'), revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 PRIMARY KEY(tenant_id,dimension_key,currency,window_id), FOREIGN KEY(tenant_id,dimension_key,currency) REFERENCES financial_limits,
 CHECK(starts_at<ends_at), CHECK(spent<=approved), CHECK(held<=approved-spent));
CREATE TABLE financial_reservations (
 tenant_id uuid NOT NULL, operation_id uuid NOT NULL, dimension_key text NOT NULL, currency text NOT NULL, window_id text NOT NULL,
 quantity bigint NOT NULL CHECK(quantity>0), state text NOT NULL CHECK(state IN('HELD','SPENT','RELEASED','CLOSED','CLOSED_RESOLVED')),
 settlement_reason text, PRIMARY KEY(tenant_id,operation_id,dimension_key,currency),
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,dimension_key,currency,window_id) REFERENCES financial_windows);
CREATE TABLE payment_account_state (
 tenant_id uuid NOT NULL REFERENCES tenants, canonical_account text NOT NULL, environment text NOT NULL,
 quarantined boolean NOT NULL DEFAULT false, stopped boolean NOT NULL DEFAULT false, revision bigint NOT NULL DEFAULT 1,
 PRIMARY KEY(tenant_id,canonical_account,environment));
CREATE TABLE bundle_dispositions (
 tenant_id uuid NOT NULL, bundle_id uuid NOT NULL, state text NOT NULL CHECK(state='CLOSED_UNCERTAIN'),
 actor_id uuid NOT NULL, reason text NOT NULL, closed_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,bundle_id), FOREIGN KEY(tenant_id,bundle_id) REFERENCES execution_bundles);
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON bundle_dispositions FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TABLE financial_configuration_events (
 tenant_id uuid NOT NULL REFERENCES tenants, event_id uuid NOT NULL DEFAULT gen_random_uuid(), actor_id uuid NOT NULL,
 body jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,event_id));
CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON financial_configuration_events FOR EACH ROW EXECUTE FUNCTION immutable_row();
DO $$DECLARE n text;BEGIN
 FOREACH n IN ARRAY ARRAY['financial_limits','financial_windows','financial_reservations','payment_account_state','bundle_dispositions','financial_configuration_events'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',n);
 END LOOP;
END$$;

CREATE FUNCTION financial_lock(t uuid) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 -- Acquired after the existing root/scopes/tenant-quota/logical-budget ranks.
 -- Configurers use this same mutex and never acquire a root afterward.
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'financial-ledger',27));
 PERFORM 1 FROM financial_limits WHERE tenant_id=t ORDER BY dimension_key,currency FOR UPDATE;
 PERFORM 1 FROM financial_windows WHERE tenant_id=t ORDER BY dimension_key,currency,window_id FOR UPDATE;
 PERFORM 1 FROM payment_account_state WHERE tenant_id=t ORDER BY canonical_account,environment FOR UPDATE;
END$$;

CREATE FUNCTION financial_configure(p jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; x jsonb; dim text; r uuid;BEGIN
 m:=gate(true);
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF jsonb_typeof(p->'limits') IS DISTINCT FROM 'array' OR jsonb_array_length(p->'limits') NOT BETWEEN 1 AND 32 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 PERFORM financial_lock(t);
 FOR x IN SELECT value FROM jsonb_array_elements(p->'limits') ORDER BY value->>'dimension_key',value->>'currency',value->>'window_id' LOOP
  dim:=x->>'dimension_key';
  IF x->>'timezone' IS DISTINCT FROM 'UTC' OR x->>'recurrence' IS DISTINCT FROM 'FIXED'
   OR coalesce(length(x->>'window_id'),0) NOT BETWEEN 1 AND 128 OR NOT EXISTS(SELECT FROM currency_catalog WHERE currency=x->>'currency') THEN PERFORM fail('INVALID_FINANCIAL_WINDOW'); END IF;
  IF dim<>'tenant' AND NOT (dim LIKE 'scope:%' AND EXISTS(SELECT FROM scopes WHERE tenant_id=t AND 'scope:'||scope_id::text=dim AND can_read_root(root_id)))
   AND NOT (dim LIKE 'account:%' AND EXISTS(SELECT FROM payment_account_aliases WHERE tenant_id=t AND 'account:'||environment||':'||canonical_account=dim)) THEN PERFORM fail('POLICY_DENIED'); END IF;
  INSERT INTO financial_limits VALUES(t,dim,x->>'currency',quantity(x->>'liability_ceiling'),0)
   ON CONFLICT(tenant_id,dimension_key,currency) DO UPDATE SET liability_ceiling=EXCLUDED.liability_ceiling;
  INSERT INTO financial_windows(tenant_id,dimension_key,currency,window_id,approved,starts_at,ends_at,timezone,recurrence)
   VALUES(t,dim,x->>'currency',x->>'window_id',quantity(x->>'approved'),(x->>'starts_at')::timestamptz,(x->>'ends_at')::timestamptz,x->>'timezone',x->>'recurrence')
   ON CONFLICT(tenant_id,dimension_key,currency,window_id) DO UPDATE SET approved=EXCLUDED.approved,revision=financial_windows.revision+1
   WHERE financial_windows.starts_at=EXCLUDED.starts_at AND financial_windows.ends_at=EXCLUDED.ends_at;
  IF NOT FOUND THEN PERFORM fail('WINDOW_IDENTITY_IMMUTABLE'); END IF;
 END LOOP;
 INSERT INTO financial_configuration_events(tenant_id,actor_id,body) VALUES(t,current_principal(),p);
END$$;

CREATE FUNCTION financial_reserve(b execution_bundles) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE e refund_entitlements; c jsonb:=b.body->'context'; cur text:=c->>'currency'; amount_ bigint; fee bigint; total bigint;
 window_ text; dim text; lim financial_limits; win financial_windows;BEGIN
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
 IF NOT FOUND THEN PERFORM fail('IDENTITY_REPREPARATION_REQUIRED'); END IF;
 amount_:=quantity(c->>'amount_minor'); fee:=quantity(coalesce(c->>'fee_ceiling_minor','0'));
 IF amount_<=0 OR fee>9223372036854775807-amount_ THEN PERFORM fail('MONEY_OVERFLOW'); END IF;
 total:=amount_+fee;
 IF NOT EXISTS(SELECT FROM currency_catalog WHERE currency=cur) THEN PERFORM fail('UNSUPPORTED_CURRENCY'); END IF;
 SELECT body->'evaluation'->>'financial_window' INTO window_ FROM contract_revisions WHERE tenant_id=b.tenant_id AND root_id=b.root_id AND revision=b.contract_revision;
 PERFORM financial_lock(b.tenant_id);
 INSERT INTO payment_account_state(tenant_id,canonical_account,environment) VALUES(b.tenant_id,e.canonical_account,e.environment) ON CONFLICT DO NOTHING;
 IF EXISTS(SELECT FROM payment_account_state WHERE tenant_id=b.tenant_id AND canonical_account=e.canonical_account AND environment=e.environment AND (quarantined OR stopped)) THEN PERFORM fail('ACCOUNT_QUARANTINED_OR_STOPPED'); END IF;
 IF EXISTS(SELECT FROM financial_reservations WHERE tenant_id=b.tenant_id AND operation_id=e.operation_id) THEN RETURN; END IF;
 FOR dim IN SELECT v FROM (SELECT 'tenant' AS v UNION SELECT 'account:'||e.environment||':'||e.canonical_account UNION SELECT 'scope:'||scope_id::text FROM ancestor_ids(b.tenant_id,b.scope_id)) keys ORDER BY v LOOP
  SELECT * INTO lim FROM financial_limits WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=cur;
  IF NOT FOUND OR total>lim.liability_ceiling-lim.liability THEN PERFORM fail('LIABILITY_CEILING_EXCEEDED'); END IF;
  SELECT * INTO win FROM financial_windows WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=cur AND window_id=window_;
  IF NOT FOUND OR win.starts_at>clock_timestamp() OR win.ends_at<=clock_timestamp() THEN PERFORM fail('FINANCIAL_WINDOW_UNAVAILABLE'); END IF;
  IF total>win.approved-win.spent-win.held THEN PERFORM fail('MONEY_BUDGET_EXCEEDED'); END IF;
  INSERT INTO financial_reservations VALUES(b.tenant_id,e.operation_id,dim,cur,window_,total,'HELD',NULL);
  UPDATE financial_windows SET held=held+total WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=cur AND window_id=window_;
  UPDATE financial_limits SET liability=liability+total WHERE tenant_id=b.tenant_id AND dimension_key=dim AND currency=cur;
 END LOOP;
 PERFORM append_event(b.tenant_id,b.root_id,'money.reserved',jsonb_build_object('operation_id',e.operation_id,'currency',cur,'quantity',total::text,'window',window_));
END$$;

CREATE FUNCTION financial_settle(t uuid,op uuid,decision text,actual bigint DEFAULT NULL) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE x financial_reservations; spend_ bigint;BEGIN
 PERFORM financial_lock(t);
 IF decision NOT IN('ISSUED','NO_LIABILITY','CLOSE_UNKNOWN') THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 FOR x IN SELECT * FROM financial_reservations WHERE tenant_id=t AND operation_id=op ORDER BY dimension_key,currency FOR UPDATE LOOP
  IF x.state NOT IN('HELD','CLOSED') THEN CONTINUE; END IF;
  IF decision='CLOSE_UNKNOWN' AND x.state='CLOSED' THEN CONTINUE; END IF;
  spend_:=CASE WHEN decision='CLOSE_UNKNOWN' THEN x.quantity WHEN decision='ISSUED' THEN actual ELSE 0 END;
  IF spend_ IS NULL OR spend_<0 OR spend_>x.quantity THEN PERFORM fail('FEE_CEILING_EXCEEDED'); END IF;
  IF x.state='HELD' THEN
   UPDATE financial_windows SET held=held-x.quantity,spent=spent+spend_ WHERE tenant_id=t AND dimension_key=x.dimension_key AND currency=x.currency AND window_id=x.window_id;
  END IF;
  -- Conservative closure retains cross-window liability. Later qualified facts
  -- can resolve that liability but never silently credit conservative spend.
  IF decision<>'CLOSE_UNKNOWN' THEN UPDATE financial_limits SET liability=liability-x.quantity WHERE tenant_id=t AND dimension_key=x.dimension_key AND currency=x.currency; END IF;
  UPDATE financial_reservations SET state=CASE WHEN decision='CLOSE_UNKNOWN' THEN 'CLOSED' WHEN x.state='CLOSED' THEN 'CLOSED_RESOLVED' WHEN decision='ISSUED' THEN 'SPENT' ELSE 'RELEASED' END,settlement_reason=decision
   WHERE tenant_id=t AND operation_id=op AND dimension_key=x.dimension_key AND currency=x.currency;
 END LOOP;
END$$;

CREATE FUNCTION financial_operation_transition() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE e refund_entitlements;BEGIN
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=NEW.tenant_id AND operation_id=NEW.operation_id;
 IF FOUND THEN
  IF NEW.state IN('FAILED_NO_EFFECT','CANCELLED_NO_ATTEMPT') AND NEW.state<>OLD.state THEN
   PERFORM financial_settle(NEW.tenant_id,NEW.operation_id,'NO_LIABILITY');
  ELSIF NEW.state='OUTCOME_UNKNOWN' AND NEW.state<>OLD.state THEN
   PERFORM financial_lock(NEW.tenant_id);
   UPDATE payment_account_state SET quarantined=true,revision=revision+1 WHERE tenant_id=NEW.tenant_id AND canonical_account=e.canonical_account AND environment=e.environment;
   UPDATE bundle_processing SET state='UNKNOWN' WHERE tenant_id=NEW.tenant_id AND bundle_id=e.bundle_id AND state='UNOBSERVED';
  END IF;
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER financial_operation AFTER UPDATE OF state ON operations FOR EACH ROW EXECUTE FUNCTION financial_operation_transition();

CREATE FUNCTION financial_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE b execution_bundles; e refund_entitlements; result jsonb;BEGIN
 PERFORM gate(); SELECT * INTO b FROM execution_bundles WHERE tenant_id=current_tenant() AND bundle_id=id;
 IF NOT FOUND OR NOT can_read_root(b.root_id) THEN PERFORM fail('NOT_FOUND'); END IF;
 SELECT * INTO e FROM refund_entitlements WHERE tenant_id=b.tenant_id AND bundle_id=id;
 result:=jsonb_build_object(
  'reservations',(SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('quantity',x.quantity::text) ORDER BY dimension_key,currency),'[]') FROM financial_reservations x WHERE tenant_id=b.tenant_id AND operation_id=e.operation_id),
  'limits',(SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('liability',x.liability::text,'liability_ceiling',x.liability_ceiling::text) ORDER BY dimension_key,currency),'[]') FROM financial_limits x WHERE tenant_id=b.tenant_id AND dimension_key IN('tenant','account:'||e.environment||':'||e.canonical_account,'scope:'||b.scope_id::text)),
  'windows',(SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('approved',x.approved::text,'spent',x.spent::text,'held',x.held::text,'revision',x.revision::text) ORDER BY dimension_key,currency,window_id),'[]') FROM financial_windows x WHERE tenant_id=b.tenant_id AND dimension_key IN('tenant','account:'||e.environment||':'||e.canonical_account,'scope:'||b.scope_id::text)),
  'account',(SELECT to_jsonb(x)||jsonb_build_object('revision',x.revision::text) FROM payment_account_state x WHERE tenant_id=b.tenant_id AND canonical_account=e.canonical_account AND environment=e.environment),
  'disposition',(SELECT to_jsonb(x) FROM bundle_dispositions x WHERE tenant_id=b.tenant_id AND bundle_id=id));
 RETURN result||jsonb_build_object('exposure_digest',kernel_semantic_digest('financial-exposure',result));
END$$;

ALTER FUNCTION bundle_gate(execution_bundles,boolean) RENAME TO bundle_gate_pre_finance;
CREATE FUNCTION bundle_gate(b execution_bundles, approved boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$DECLARE e refund_entitlements;BEGIN
 PERFORM bundle_gate_pre_finance(b,approved);
 IF approved THEN
  SELECT * INTO e FROM refund_entitlements WHERE tenant_id=b.tenant_id AND bundle_id=b.bundle_id;
  IF EXISTS(SELECT FROM payment_account_state WHERE tenant_id=b.tenant_id AND canonical_account=e.canonical_account AND environment=e.environment AND (quarantined OR stopped)) THEN PERFORM fail('ACCOUNT_QUARANTINED_OR_STOPPED'); END IF;
  IF EXISTS(SELECT FROM financial_reservations fr JOIN financial_windows fw USING(tenant_id,dimension_key,currency,window_id)
   JOIN operations o ON o.tenant_id=fr.tenant_id AND o.operation_id=fr.operation_id
   WHERE fr.tenant_id=b.tenant_id AND fr.operation_id=e.operation_id AND o.attempt_count=0 AND fw.ends_at<=clock_timestamp()) THEN PERFORM fail('FINANCIAL_WINDOW_EXPIRED'); END IF;
 END IF;
END$$;

ALTER FUNCTION bundle_snapshot(uuid) RENAME TO bundle_snapshot_pre_finance;
REVOKE ALL ON FUNCTION bundle_snapshot_pre_finance(uuid) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_snapshot(id uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 RETURN bundle_snapshot_pre_finance(id)||jsonb_build_object('financial',financial_snapshot(id));
END$$;

ALTER FUNCTION bundle_command(text,text,jsonb) RENAME TO bundle_command_pre_finance;
REVOKE ALL ON FUNCTION bundle_command_pre_finance(text,text,jsonb) FROM PUBLIC,steerarco_api,steerarco_broker;
CREATE FUNCTION bundle_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant(); m memberships; b execution_bundles; e refund_entitlements; result jsonb; o operations;
 obs jsonb; actual bigint; fee bigint; old command_dedup; h text; x record; closed_ boolean; prior_ bundle_observations; proc bundle_processing;BEGIN
 m:=gate();
 IF route_ IN('reserve','close_unknown','quarantine_ack','observe') THEN
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||current_principal()::text||'bundle.'||route_||key_,0));
 END IF;
 SELECT * INTO b FROM execution_bundles WHERE tenant_id=t AND bundle_id=(p->>'bundle_id')::uuid;
 IF route_ IN('reserve','close_unknown','quarantine_ack','observe') THEN
  IF b.bundle_id IS NULL THEN PERFORM fail('NOT_FOUND'); END IF;
  PERFORM lock_chain(t,b.root_id,b.scope_id);
  PERFORM financial_lock(t);
  SELECT * INTO e FROM refund_entitlements WHERE tenant_id=t AND bundle_id=b.bundle_id;
 END IF;
 IF route_='reserve' THEN PERFORM financial_reserve(b); END IF;
 IF route_ IN('close_unknown','quarantine_ack') THEN
  IF m.principal_kind<>'HUMAN' OR m.role<>'owner' OR NOT pg_has_role(session_user,'steerarco_api','member')
   OR NOT EXISTS(SELECT FROM roots WHERE tenant_id=t AND root_id=b.root_id AND owner_id=current_principal()) THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  h:=kernel_semantic_digest('financial-command',p);
  SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=current_principal() AND route='finance.'||route_ AND command_key=key_;
  IF FOUND THEN
   IF old.request_digest<>h THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;
   RETURN bundle_snapshot(b.bundle_id);
  END IF;
  IF p->>'exposure_digest' IS DISTINCT FROM financial_snapshot(b.bundle_id)->>'exposure_digest' THEN PERFORM fail('EXPOSURE_CHANGED'); END IF;
  IF route_='close_unknown' THEN
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=e.operation_id FOR UPDATE;
   IF o.state<>'OUTCOME_UNKNOWN' OR coalesce(length(p->>'reason'),0) NOT BETWEEN 1 AND 1024 THEN PERFORM fail('INVALID_TRANSITION'); END IF;
   PERFORM ledger_settle(t,o.operation_id,NULL,true);
   PERFORM financial_settle(t,o.operation_id,'CLOSE_UNKNOWN');
   UPDATE operations SET state='CONSERVATIVE_SPENT' WHERE tenant_id=t AND operation_id=o.operation_id;
   FOR x IN SELECT o2.* FROM operations o2 JOIN bundle_effects be USING(tenant_id,operation_id) WHERE be.tenant_id=t AND be.bundle_id=b.bundle_id AND o2.attempt_count=0 AND o2.state IN('PROPOSED','RESERVED') LOOP
    PERFORM ledger_settle(t,x.operation_id,NULL,false);
    UPDATE operations SET state='CANCELLED_NO_ATTEMPT' WHERE tenant_id=t AND operation_id=x.operation_id;
   END LOOP;
   INSERT INTO bundle_dispositions VALUES(t,b.bundle_id,'CLOSED_UNCERTAIN',current_principal(),p->>'reason',clock_timestamp());
   UPDATE roots SET lifecycle='QUIESCENT' WHERE tenant_id=t AND root_id=b.root_id;
  ELSE
   IF m.entitlement->>'evaluation' IS DISTINCT FROM 'true' THEN PERFORM fail('POLICY_DENIED'); END IF;
   IF quantity(p->>'expected_revision') IS DISTINCT FROM (SELECT revision FROM payment_account_state WHERE tenant_id=t AND canonical_account=e.canonical_account AND environment=e.environment) THEN PERFORM fail('VERSION_CHANGED'); END IF;
   IF EXISTS(SELECT FROM financial_limits WHERE tenant_id=t AND liability>liability_ceiling) THEN PERFORM fail('LIABILITY_CEILING_EXCEEDED'); END IF;
   UPDATE payment_account_state SET quarantined=false,revision=revision+1 WHERE tenant_id=t AND canonical_account=e.canonical_account AND environment=e.environment;
  END IF;
  PERFORM append_event(t,b.root_id,'finance.'||route_,jsonb_build_object('actor_id',current_principal(),'exposure_digest',p->>'exposure_digest'));
  result:=bundle_snapshot(b.bundle_id);
  INSERT INTO command_dedup VALUES(t,current_principal(),'finance.'||route_,key_,h,result);
  RETURN result;
 END IF;
 IF route_='observe' THEN
  obs:=p->'observation';
  IF obs->>'state'='FAILED' AND obs->>'no_remaining_liability' IS DISTINCT FROM 'true' THEN PERFORM fail('FINANCIAL_LIABILITY_UNRESOLVED'); END IF;
  fee:=quantity(obs->>'fee_minor');
  IF fee>quantity(coalesce(b.body->'context'->>'fee_ceiling_minor','0')) THEN PERFORM fail('FEE_CEILING_EXCEEDED'); END IF;
  actual:=quantity(b.body->'context'->>'amount_minor')+fee;
  SELECT EXISTS(SELECT FROM bundle_dispositions WHERE tenant_id=t AND bundle_id=b.bundle_id) INTO closed_;
  IF closed_ THEN
   PERFORM bundle_broker();
   SELECT * INTO o FROM operations WHERE tenant_id=t AND operation_id=e.operation_id;
   IF obs->>'operation_id' IS DISTINCT FROM o.operation_id::text OR obs->>'request_digest' IS DISTINCT FROM o.request_digest OR obs->'binding' IS DISTINCT FROM b.body->'context' THEN PERFORM fail('OBSERVATION_BINDING_MISMATCH'); END IF;
   SELECT * INTO proc FROM bundle_processing WHERE tenant_id=t AND bundle_id=b.bundle_id FOR UPDATE;
   IF proc.provider_id IS NOT NULL AND obs->>'provider_id' IS DISTINCT FROM proc.provider_id THEN PERFORM fail('OBSERVATION_BINDING_MISMATCH'); END IF;
   SELECT * INTO prior_ FROM bundle_observations WHERE tenant_id=t AND bundle_id=b.bundle_id AND event_id=obs->>'event_id';
   IF FOUND THEN
    IF prior_.digest<>kernel_semantic_digest('bundle-observation',obs) THEN
     UPDATE bundle_processing SET incident=true WHERE tenant_id=t AND bundle_id=b.bundle_id;
     PERFORM append_event(t,b.root_id,'bundle.receipt_conflict',obs);
    END IF;
   ELSE
    IF quantity(obs->>'sequence')<=proc.observation_sequence THEN PERFORM fail('STALE_OBSERVATION'); END IF;
    IF proc.state='FAILED' OR (proc.state='ISSUED' AND obs->>'state' IN('PENDING','UNKNOWN')) THEN PERFORM fail('OBSERVATION_CONFLICT'); END IF;
    INSERT INTO bundle_observations(tenant_id,bundle_id,event_id,operation_id,digest,body) VALUES(t,b.bundle_id,obs->>'event_id',o.operation_id,kernel_semantic_digest('bundle-observation',obs),obs);
    UPDATE bundle_processing SET state=obs->>'state',provider_id=obs->>'provider_id',observation_sequence=quantity(obs->>'sequence'),incident=true WHERE tenant_id=t AND bundle_id=b.bundle_id;
    PERFORM append_event(t,b.root_id,'finance.late_closed_evidence',obs);
   END IF;
   result:=bundle_snapshot(b.bundle_id);
  ELSE result:=bundle_command_pre_finance(route_,key_,p); END IF;
  -- Conflicting same-ID evidence is retained as an incident, never settlement.
  IF EXISTS(SELECT FROM bundle_observations WHERE tenant_id=t AND bundle_id=b.bundle_id AND event_id=obs->>'event_id' AND digest=kernel_semantic_digest('bundle-observation',obs)) THEN
   IF obs->>'state'='ISSUED' THEN PERFORM financial_settle(t,e.operation_id,'ISSUED',actual);
   ELSIF obs->>'state'='FAILED' THEN PERFORM financial_settle(t,e.operation_id,'NO_LIABILITY'); END IF;
  END IF;
  RETURN bundle_snapshot(b.bundle_id);
 END IF;
 RETURN bundle_command_pre_finance(route_,key_,p);
END$$;

REVOKE ALL ON FUNCTION financial_lock(uuid),financial_configure(jsonb),financial_reserve(execution_bundles),financial_settle(uuid,uuid,text,bigint),
 financial_operation_transition(),financial_snapshot(uuid),bundle_gate_pre_finance(execution_bundles,boolean),bundle_gate(execution_bundles,boolean),bundle_snapshot(uuid),bundle_command(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION financial_configure(jsonb) TO steerarco_api;
GRANT EXECUTE ON FUNCTION financial_snapshot(uuid),bundle_snapshot(uuid),bundle_command(text,text,jsonb) TO steerarco_api,steerarco_broker;
INSERT INTO schema_migrations VALUES('027_financial_exposure',now());
COMMIT;
