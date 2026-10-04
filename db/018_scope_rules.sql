-- Typed restriction records reuse policy_versions and its existing policy epoch.
-- No new authority, accounting, approval or execution representation is created.
BEGIN;
SET search_path=steerarco,pg_catalog,pg_temp;
CREATE TABLE scope_rule_templates (
 tenant_id uuid NOT NULL REFERENCES tenants,name text NOT NULL,
 revision bigint NOT NULL CHECK(revision>0),body jsonb NOT NULL,digest digest256 NOT NULL,
 created_by uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,name,revision));
CREATE TABLE root_scope_rule_bindings (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,policy_epoch bigint NOT NULL,
 policy_digest digest256 NOT NULL,policy_body jsonb NOT NULL,proposal jsonb NOT NULL,
 contract_digest digest256 NOT NULL,accepted_by uuid NOT NULL,
 accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,root_id),FOREIGN KEY(tenant_id,root_id) REFERENCES roots,
 FOREIGN KEY(tenant_id,policy_epoch) REFERENCES policy_versions(tenant_id,epoch));

CREATE FUNCTION validate_scope_rules(body_ jsonb) RETURNS void LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE field_ text;item_ jsonb;keys_ text[]:=ARRAY['schema_version','name','agents','connections','packages','actions','accounts','repositories','calendars','document_ids','recipients','destinations','permissions','budgets','valid_from','valid_until','deadline','required_approval','prohibited_actions'];BEGIN
 IF jsonb_typeof(body_) IS DISTINCT FROM 'object' OR body_->>'schema_version' IS DISTINCT FROM 'steerarco.scope_rules/1' OR (body_-keys_)<>'{}'::jsonb OR NOT body_ ?& keys_ OR octet_length(body_::text)>65536 OR jsonb_typeof(body_->'name')<>'string' OR length(body_->>'name') NOT BETWEEN 1 AND 128 THEN PERFORM fail('UNSUPPORTED_SCOPE_RULE'); END IF;
 FOREACH field_ IN ARRAY ARRAY['agents','connections','packages','actions','accounts','repositories','calendars','document_ids','recipients','destinations','permissions','required_approval','prohibited_actions'] LOOP
  IF jsonb_typeof(body_->field_)<>'array' OR jsonb_array_length(body_->field_)>100 THEN PERFORM fail('INVALID_RULE_LIST'); END IF;
  FOR item_ IN SELECT value FROM jsonb_array_elements(body_->field_) LOOP
   IF jsonb_typeof(item_)<>'string' OR length(item_#>>'{}') NOT BETWEEN 1 AND 2048 OR item_#>>'{}' ~ '[[:cntrl:]*]' THEN PERFORM fail('INVALID_RULE_LIST'); END IF;
   IF field_ IN('agents','connections','document_ids') AND (item_#>>'{}')::uuid::text IS DISTINCT FROM item_#>>'{}' THEN PERFORM fail('INVALID_RULE_ID'); END IF;
  END LOOP;
  IF jsonb_array_length(body_->field_)<>(SELECT count(DISTINCT value) FROM jsonb_array_elements(body_->field_)) THEN PERFORM fail('INVALID_RULE_LIST'); END IF;
 END LOOP;
 IF EXISTS(SELECT FROM jsonb_array_elements_text(body_->'permissions') x WHERE x NOT IN('read','write','send')) THEN PERFORM fail('UNSUPPORTED_SCOPE_PERMISSION'); END IF;
 IF body_->'prohibited_actions' ? 'docs.restore' OR body_->'required_approval' ? 'docs.restore' THEN PERFORM fail('UNSUPPORTED_RECOVERY_SCOPE_RULE'); END IF;
 IF body_->'required_approval' ?| ARRAY['model.request','task.observe'] THEN PERFORM fail('UNSUPPORTED_APPROVAL_RULE'); END IF;
 IF jsonb_typeof(body_->'budgets')<>'object' OR NOT (body_->'budgets') ?& ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] OR ((body_->'budgets')-ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'])<>'{}' THEN PERFORM fail('UNSUPPORTED_SCOPE_BUDGET'); END IF;
 FOREACH field_ IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP PERFORM quantity(body_->'budgets'->>field_); END LOOP;
 FOREACH field_ IN ARRAY ARRAY['valid_from','valid_until','deadline'] LOOP
  IF body_->field_<>'null' THEN
   IF jsonb_typeof(body_->field_)<>'string' OR body_->>field_ !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$' THEN PERFORM fail('INVALID_RULE_TIME'); END IF;
   PERFORM (body_->>field_)::timestamptz;
  END IF;
 END LOOP;
 IF (body_->>'valid_from')::timestamptz >= (body_->>'valid_until')::timestamptz THEN PERFORM fail('INVALID_RULE_WINDOW'); END IF;
END$$;

CREATE FUNCTION validate_scope_proposal(body_ jsonb) RETURNS void LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE field_ text;item_ jsonb;BEGIN
 IF jsonb_typeof(body_) IS DISTINCT FROM 'object' OR NOT body_ ?& ARRAY['action','permission'] OR (body_-ARRAY['action','permission','agent_id','connection_id','package','account','repository','calendar','document_ids','recipients','destinations','deadline','costs'])<>'{}' OR octet_length(body_::text)>65536 THEN PERFORM fail('UNSUPPORTED_SCOPE_PROPOSAL'); END IF;
 FOR field_,item_ IN SELECT key,value FROM jsonb_each(body_) LOOP
  IF field_ IN('document_ids','recipients','destinations') THEN
   IF jsonb_typeof(item_)<>'array' OR jsonb_array_length(item_)>100 OR EXISTS(SELECT FROM jsonb_array_elements(item_) x WHERE jsonb_typeof(x)<>'string' OR length(x#>>'{}') NOT BETWEEN 1 AND 2048 OR x#>>'{}' ~ '[[:cntrl:]*]') THEN PERFORM fail('INVALID_RULE_LIST'); END IF;
   IF field_='document_ids' THEN PERFORM value::uuid FROM jsonb_array_elements_text(item_); END IF;
  ELSIF field_='costs' THEN
   IF jsonb_typeof(item_)<>'object' OR (item_-ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'])<>'{}' THEN PERFORM fail('UNSUPPORTED_SCOPE_BUDGET'); END IF;
   PERFORM quantity(value#>>'{}') FROM jsonb_each(item_);
  ELSE
   IF jsonb_typeof(item_)<>'string' OR length(item_#>>'{}') NOT BETWEEN 1 AND 2048 OR item_#>>'{}' ~ '[[:cntrl:]*]' THEN PERFORM fail('INVALID_SCOPE_PROPOSAL'); END IF;
   IF field_ IN('agent_id','connection_id') THEN PERFORM (item_#>>'{}')::uuid; END IF;
   IF field_='deadline' THEN
    IF item_#>>'{}' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$' THEN PERFORM fail('INVALID_RULE_TIME'); END IF;
    PERFORM (item_#>>'{}')::timestamptz;
   END IF;
  END IF;
 END LOOP;
 IF body_->>'permission' NOT IN('read','write','send') THEN PERFORM fail('UNSUPPORTED_SCOPE_PERMISSION'); END IF;
END$$;

CREATE FUNCTION scope_rule_reasons(body_ jsonb,proposal_ jsonb,at_ timestamptz) RETURNS text[] LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE reasons_ text[]:='{}';field_ text;target_ text;amount_ jsonb;BEGIN
 PERFORM validate_scope_proposal(proposal_);
 IF body_ IS NULL OR body_='null' THEN RETURN ARRAY['MISSING_POLICY_AUTHORITY']; END IF;
 PERFORM validate_scope_rules(body_);
 IF body_->'prohibited_actions' ? (proposal_->>'action') THEN reasons_:=array_append(reasons_,'HARD_DENIAL'); END IF;
 IF NOT body_->'actions' ? (proposal_->>'action') THEN reasons_:=array_append(reasons_,'ACTION_OUTSIDE_POLICY'); END IF;
 IF NOT body_->'permissions' ? (proposal_->>'permission') THEN reasons_:=array_append(reasons_,'PERMISSION_OUTSIDE_POLICY'); END IF;
 FOR field_,target_ IN VALUES('agent_id','agents'),('connection_id','connections'),('package','packages'),('account','accounts'),('repository','repositories'),('calendar','calendars') LOOP
  IF proposal_ ? field_ AND NOT body_->target_ ? (proposal_->>field_) THEN reasons_:=array_append(reasons_,upper(field_)||'_OUTSIDE_POLICY'); END IF;
 END LOOP;
 FOREACH field_ IN ARRAY ARRAY['document_ids','recipients','destinations'] LOOP
  IF NOT body_->field_ @> coalesce(proposal_->field_,'[]') THEN reasons_:=array_append(reasons_,upper(field_)||'_OUTSIDE_POLICY'); END IF;
 END LOOP;
 IF at_<(body_->>'valid_from')::timestamptz THEN reasons_:=array_append(reasons_,'POLICY_WINDOW_NOT_OPEN'); END IF;
 IF at_>=(body_->>'valid_until')::timestamptz THEN reasons_:=array_append(reasons_,'POLICY_WINDOW_CLOSED'); END IF;
 IF at_>=(body_->>'deadline')::timestamptz THEN reasons_:=array_append(reasons_,'POLICY_DEADLINE_EXPIRED'); END IF;
 IF proposal_ ? 'deadline' THEN
  IF at_>=(proposal_->>'deadline')::timestamptz THEN reasons_:=array_append(reasons_,'TASK_DEADLINE_EXPIRED'); END IF;
  IF (proposal_->>'deadline')::timestamptz>(body_->>'deadline')::timestamptz OR (proposal_->>'deadline')::timestamptz>(body_->>'valid_until')::timestamptz THEN reasons_:=array_append(reasons_,'TASK_DEADLINE_OUTSIDE_POLICY'); END IF;
 END IF;
 FOR field_,amount_ IN SELECT key,value FROM jsonb_each(coalesce(proposal_->'costs','{}')) LOOP
  IF quantity(amount_#>>'{}')>quantity(body_->'budgets'->>field_) THEN reasons_:=array_append(reasons_,'BUDGET_CAP_EXCEEDED:'||field_); END IF;
 END LOOP;
 RETURN reasons_;
END$$;

CREATE FUNCTION scope_rules_read(kind_ text,id_ text DEFAULT NULL) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();m memberships;p policy_versions;b root_scope_rule_bindings;result_ jsonb;BEGIN
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') AND NOT (pg_has_role(session_user,'steerarco_broker','member') AND m.principal_kind='SERVICE' AND m.role='service' AND kind_ IN('policy','root')) THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF kind_='policy' THEN
  SELECT v.* INTO p FROM policy_versions v JOIN tenants q ON q.tenant_id=v.tenant_id AND q.policy_epoch=v.epoch WHERE q.tenant_id=t;
  RETURN jsonb_build_object('policy',p.body->'scope_rules','revision',p.epoch::text,'policy_epoch',p.epoch::text,'digest',p.digest,'server_time',clock_timestamp());
 ELSIF kind_='templates' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(x)||jsonb_build_object('revision',x.revision::text)),'[]') INTO result_ FROM(SELECT DISTINCT ON(name) * FROM scope_rule_templates WHERE tenant_id=t ORDER BY name,revision DESC LIMIT 100) x;RETURN result_;
 ELSIF kind_='root' THEN
  SELECT * INTO b FROM root_scope_rule_bindings WHERE tenant_id=t AND root_id=id_::uuid;
  IF NOT FOUND THEN PERFORM fail('NOT_FOUND'); END IF;
  IF NOT can_read_root(b.root_id) THEN PERFORM fail('POLICY_DENIED'); END IF;
  RETURN jsonb_build_object('root_id',b.root_id,'policy',b.policy_body,'revision',b.policy_epoch::text,'policy_epoch',b.policy_epoch::text,'digest',b.policy_digest,'proposal',b.proposal);
 ELSE PERFORM fail('UNSUPPORTED_COMMAND');END IF;
END$$;

CREATE FUNCTION scope_rules_command(route_ text,key_ text,p jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE t uuid:=current_tenant();actor uuid:=current_principal();m memberships;old command_dedup;hash_ text;response_ jsonb;policy_ policy_versions;epoch_ bigint;body_ jsonb;revision_ bigint;root_ roots;c contract_revisions;b root_scope_rule_bindings;field_ text;reasons_ text[];BEGIN
 -- Configuration mutation locks policy before memberships/root/ledger rows.
 IF route_='publish' THEN PERFORM 1 FROM tenants WHERE tenant_id=t FOR UPDATE; END IF;
 m:=gate();
 IF NOT pg_has_role(session_user,'steerarco_api','member') OR m.principal_kind<>'HUMAN' OR m.role NOT IN('owner','admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
 IF key_ IS NULL OR key_ !~ '^[!-~]{1,128}$' OR jsonb_typeof(p) IS DISTINCT FROM 'object' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 hash_:=kernel_semantic_digest('scope-rules-command',p);
 PERFORM pg_advisory_xact_lock(hashtextextended(t::text||actor::text||'scope-rules.'||route_||key_,0));
 SELECT * INTO old FROM command_dedup WHERE tenant_id=t AND principal_id=actor AND route='scope-rules.'||route_ AND command_key=key_;
 IF FOUND THEN IF old.request_digest<>hash_ THEN PERFORM fail('COMMAND_HASH_MISMATCH'); END IF;RETURN old.response_reference; END IF;
 SELECT v.* INTO policy_ FROM policy_versions v JOIN tenants q ON q.tenant_id=v.tenant_id AND q.policy_epoch=v.epoch WHERE q.tenant_id=t;
 IF route_='publish' THEN
  IF NOT p ?& ARRAY['expected_revision','policy'] OR (p-ARRAY['expected_revision','policy'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  IF quantity(p->>'expected_revision')<>policy_.epoch THEN PERFORM fail('VERSION_CHANGED'); END IF;
  PERFORM validate_scope_rules(p->'policy');epoch_:=policy_.epoch+1;body_:=policy_.body||jsonb_build_object('scope_rules',p->'policy');
  INSERT INTO policy_versions VALUES(t,epoch_,body_,kernel_semantic_digest('policy',body_),clock_timestamp()) RETURNING * INTO policy_;
  UPDATE tenants SET policy_epoch=epoch_ WHERE tenant_id=t;
  response_:=jsonb_build_object('policy',p->'policy','revision',epoch_::text,'policy_epoch',epoch_::text,'digest',policy_.digest,'server_time',clock_timestamp());
 ELSIF route_='template' THEN
  IF NOT p ?& ARRAY['name','expected_revision','policy'] OR (p-ARRAY['name','expected_revision','policy'])<>'{}' OR length(p->>'name') NOT BETWEEN 1 AND 128 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  PERFORM validate_scope_rules(p->'policy');
  PERFORM pg_advisory_xact_lock(hashtextextended(t::text||'scope-template.'||(p->>'name'),0));
  SELECT coalesce(max(revision),0) INTO revision_ FROM scope_rule_templates WHERE tenant_id=t AND name=p->>'name';
  IF quantity(p->>'expected_revision')<>revision_ THEN PERFORM fail('VERSION_CHANGED'); END IF;
  INSERT INTO scope_rule_templates VALUES(t,p->>'name',revision_+1,p->'policy',kernel_semantic_digest('scope-rules',p->'policy'),actor,clock_timestamp());
  response_:=jsonb_build_object('name',p->>'name','revision',(revision_+1)::text,'policy',p->'policy','digest',kernel_semantic_digest('scope-rules',p->'policy'));
 ELSIF route_='bind' THEN
  IF NOT p ?& ARRAY['root_id','proposal'] OR (p-ARRAY['root_id','proposal'])<>'{}' THEN PERFORM fail('INVALID_SCHEMA'); END IF;
  SELECT * INTO root_ FROM roots WHERE tenant_id=t AND root_id=(p->>'root_id')::uuid FOR UPDATE;
  IF NOT FOUND OR (root_.owner_id<>actor AND m.role<>'admin') THEN PERFORM fail('POLICY_DENIED'); END IF;
  IF root_.lifecycle<>'DRAFT' OR EXISTS(SELECT FROM operations WHERE tenant_id=t AND root_id=root_.root_id) THEN PERFORM fail('TASK_ALREADY_STARTED'); END IF;
  SELECT * INTO c FROM contract_revisions WHERE tenant_id=t AND root_id=root_.root_id AND revision=root_.current_revision;
  reasons_:=scope_rule_reasons(policy_.body->'scope_rules',p->'proposal',clock_timestamp());
  IF cardinality(reasons_)>0 THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
  IF p->'proposal' ? 'agent_id' AND NOT EXISTS(SELECT FROM memberships WHERE tenant_id=t AND principal_id=(p->'proposal'->>'agent_id')::uuid AND principal_kind='AGENT' AND role='agent' AND revoked_at IS NULL) THEN PERFORM fail('AGENT_AUTHORITY_MISMATCH'); END IF;
  IF EXISTS(SELECT FROM jsonb_array_elements(c.body->'scope'->'allowed_actions') x WHERE x->>'name'<>'docs.restore' AND NOT policy_.body->'scope_rules'->'actions' ? (x->>'name')) THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
  FOREACH field_ IN ARRAY ARRAY['to','cc','bcc'] LOOP IF NOT (policy_.body->'scope_rules'->'recipients') @> (c.body->'scope'->field_) THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF; END LOOP;
  IF NOT (policy_.body->'scope_rules'->'document_ids') @> (c.body->'scope'->'document_ids') THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
  FOREACH field_ IN ARRAY ARRAY['read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'] LOOP IF quantity(c.body->'budgets'->>field_)>quantity(policy_.body->'scope_rules'->'budgets'->>field_) THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF; END LOOP;
  IF root_.deadline>(policy_.body->'scope_rules'->>'deadline')::timestamptz OR root_.deadline>(policy_.body->'scope_rules'->>'valid_until')::timestamptz THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
  SELECT * INTO b FROM root_scope_rule_bindings WHERE tenant_id=t AND root_id=root_.root_id;
  IF FOUND THEN
   IF b.policy_epoch<>policy_.epoch OR b.proposal<>p->'proposal' OR b.contract_digest<>c.digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
  ELSE
   INSERT INTO root_scope_rule_bindings VALUES(t,root_.root_id,policy_.epoch,policy_.digest,policy_.body->'scope_rules',p->'proposal',c.digest,actor,clock_timestamp()) RETURNING * INTO b;
   PERFORM append_event(t,root_.root_id,'scope_rules.bound',jsonb_build_object('policy_epoch',b.policy_epoch::text,'policy_digest',b.policy_digest));
  END IF;
  response_:=jsonb_build_object('root_id',b.root_id,'revision',b.policy_epoch::text,'policy_epoch',b.policy_epoch::text,'digest',b.policy_digest);
 ELSE PERFORM fail('UNSUPPORTED_COMMAND'); END IF;
 INSERT INTO command_dedup VALUES(t,actor,'scope-rules.'||route_,key_,hash_,response_);RETURN response_;
END$$;

CREATE FUNCTION require_scope_rule_operation(o operations) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b root_scope_rule_bindings;p policy_versions;proposal_ jsonb;field_ text;binding_ jsonb;c contract_revisions;action_ jsonb;BEGIN
 IF o.mode<>'FORWARD' THEN RETURN; END IF;
 SELECT v.* INTO p FROM policy_versions v JOIN tenants t ON t.tenant_id=v.tenant_id AND t.policy_epoch=v.epoch WHERE t.tenant_id=o.tenant_id;
 SELECT * INTO b FROM root_scope_rule_bindings WHERE tenant_id=o.tenant_id AND root_id=o.root_id;
 IF NOT FOUND THEN
  IF p.body->'scope_rules' IS NOT NULL AND p.body->'scope_rules'<>'null' THEN PERFORM fail('MISSING_POLICY_BINDING'); END IF;
  RETURN; -- No configured structured policy: historical Phase 1 gates apply.
 END IF;
 SELECT * INTO c FROM contract_revisions WHERE tenant_id=o.tenant_id AND root_id=o.root_id AND revision=o.contract_revision;
 SELECT value INTO action_ FROM jsonb_array_elements(c.body->'scope'->'allowed_actions') WHERE value->>'digest'=o.action_digest;
 IF action_ IS NULL THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
 binding_:=jsonb_build_object('revision',b.policy_epoch::text,'policy_epoch',b.policy_epoch::text,'digest',b.policy_digest);
 IF b.policy_epoch<>p.epoch OR o.policy_epoch<>p.epoch THEN PERFORM fail('POLICY_REVISION_CHANGED'); END IF;
 IF b.contract_digest<>c.digest THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
 IF o.manifest->>'schema_version'='steerarco.connected_action/1' OR o.source_versions ? 'scope_proposal' THEN
  IF o.source_versions->'scope_policy_binding' IS DISTINCT FROM binding_ THEN PERFORM fail('POLICY_REVISION_CHANGED'); END IF;
  proposal_:=o.source_versions->'scope_proposal';
  IF proposal_->>'action' IS DISTINCT FROM (o.binding->'action'->>'name') OR proposal_->>'action' IS DISTINCT FROM action_->>'name' THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
 ELSE
  -- Existing adapters already freeze the typed action, exact recipients and
  -- document ID. Derive restrictions from those retained records, never from
  -- an agent's explanation. This keeps the original execution representation.
  proposal_:=b.proposal||jsonb_build_object('action',action_->>'name','permission',CASE WHEN action_->>'name'='mail.send' THEN 'send' ELSE 'write' END);
  IF o.binding ? 'document_id' THEN proposal_:=proposal_||jsonb_build_object('document_ids',jsonb_build_array(o.binding->>'document_id')); END IF;
  IF action_->>'name'='mail.send' THEN
   proposal_:=proposal_||jsonb_build_object('recipients',coalesce(o.manifest->'to',c.body->'scope'->'to')||coalesce(o.manifest->'cc',c.body->'scope'->'cc')||coalesce(o.manifest->'bcc',c.body->'scope'->'bcc'));
  END IF;
 END IF;
 IF proposal_ ? 'agent_id' AND NOT EXISTS(SELECT FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=(proposal_->>'agent_id')::uuid AND principal_kind='AGENT' AND role='agent' AND revoked_at IS NULL) THEN PERFORM fail('AGENT_AUTHORITY_MISMATCH'); END IF;
 IF EXISTS(SELECT FROM memberships WHERE tenant_id=o.tenant_id AND principal_id=o.requested_by AND principal_kind='AGENT') AND proposal_->>'agent_id' IS DISTINCT FROM o.requested_by::text THEN PERFORM fail('AGENT_AUTHORITY_MISMATCH'); END IF;
 IF cardinality(scope_rule_reasons(p.body->'scope_rules',proposal_,clock_timestamp()))>0 OR cardinality(scope_rule_reasons(b.policy_body,proposal_,clock_timestamp()))>0 THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
 FOREACH field_ IN ARRAY ARRAY['agent_id','connection_id','package','account','repository','calendar'] LOOP
  IF proposal_->field_ IS DISTINCT FROM b.proposal->field_ THEN PERFORM fail('CONFIRMED_SCOPE_CHANGED'); END IF;
 END LOOP;
 FOREACH field_ IN ARRAY ARRAY['document_ids','recipients','destinations'] LOOP
  IF NOT coalesce(b.proposal->field_,'[]') @> coalesce(proposal_->field_,'[]') THEN PERFORM fail('CONFIRMED_SCOPE_CHANGED'); END IF;
 END LOOP;
 IF o.state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED') AND (p.body->'scope_rules'->'required_approval' ? (proposal_->>'action') OR b.policy_body->'required_approval' ? (proposal_->>'action')) AND NOT EXISTS(SELECT FROM approvals WHERE tenant_id=o.tenant_id AND operation_id=o.operation_id AND decision='APPROVE' AND binding_digest=o.binding_digest AND policy_epoch=o.policy_epoch AND commit_before>clock_timestamp()) THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
END$$;

CREATE FUNCTION guard_scope_rule_operation() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 IF NEW.mode='FORWARD' AND (TG_OP='INSERT' OR NEW.state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED')) THEN PERFORM require_scope_rule_operation(NEW); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER scope_rule_operation BEFORE INSERT OR UPDATE OF state ON operations FOR EACH ROW EXECUTE FUNCTION guard_scope_rule_operation();

CREATE FUNCTION guard_scope_rule_version() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE operation_ operations;BEGIN
 IF NEW.operation_id IS NOT NULL THEN
  SELECT * INTO operation_ FROM operations WHERE tenant_id=NEW.tenant_id AND operation_id=NEW.operation_id;
  PERFORM require_scope_rule_operation(operation_);
 END IF;RETURN NEW;
END$$;
CREATE TRIGGER scope_rule_version BEFORE INSERT ON versions FOR EACH ROW EXECUTE FUNCTION guard_scope_rule_version();

-- The connected-service extension can wrap this live gate in its subsequent
-- migration. Existing exact approval/source/accounting gates remain intact.
ALTER FUNCTION live_gate(operations,boolean) RENAME TO live_gate_before_scope_rules;
CREATE FUNCTION live_gate(o operations,needs_approval boolean DEFAULT true) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$BEGIN
 PERFORM require_scope_rule_operation(o);
 PERFORM live_gate_before_scope_rules(o,needs_approval);
END$$;

CREATE FUNCTION require_scope_rule_root(t uuid,r uuid) RETURNS root_scope_rule_bindings LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b root_scope_rule_bindings;p policy_versions;BEGIN
 SELECT v.* INTO p FROM policy_versions v JOIN tenants q ON q.tenant_id=v.tenant_id AND q.policy_epoch=v.epoch WHERE q.tenant_id=t;
 SELECT * INTO b FROM root_scope_rule_bindings WHERE tenant_id=t AND root_id=r;
 IF NOT FOUND THEN
  IF p.body->'scope_rules' IS NOT NULL AND p.body->'scope_rules'<>'null' THEN PERFORM fail('MISSING_POLICY_BINDING'); END IF;
  RETURN b;
 END IF;
 IF b.policy_epoch<>p.epoch THEN PERFORM fail('POLICY_REVISION_CHANGED'); END IF;
 IF b.contract_digest IS DISTINCT FROM (SELECT c.digest FROM contract_revisions c JOIN roots q USING(tenant_id,root_id) WHERE c.tenant_id=t AND c.root_id=r AND c.revision=q.current_revision) THEN PERFORM fail('APPROVAL_BINDING_MISMATCH'); END IF;
 RETURN b;
END$$;

CREATE FUNCTION guard_scope_rule_model() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b root_scope_rule_bindings;p policy_versions;proposal_ jsonb;package_ text;BEGIN
 b:=require_scope_rule_root(NEW.tenant_id,NEW.root_id);
 IF b.root_id IS NULL THEN RETURN NEW; END IF;
 SELECT body INTO p.body FROM policy_versions WHERE tenant_id=NEW.tenant_id AND epoch=b.policy_epoch;
 SELECT pkg.name INTO package_ FROM agent_task_bindings a JOIN approved_domain_packages pkg ON pkg.tenant_id=a.tenant_id AND pkg.digest=a.package_digest WHERE a.tenant_id=NEW.tenant_id AND a.root_id=NEW.root_id;
 proposal_:=jsonb_build_object('action','model.request','permission','read','package',package_,'destinations',jsonb_build_array(NEW.endpoint),
  'costs',jsonb_build_object('attempt_calls','1','app_egress_bytes',(NEW.request_bytes+NEW.output_max_bytes)::text));
 IF EXISTS(SELECT FROM memberships WHERE tenant_id=NEW.tenant_id AND principal_id=NEW.principal_id AND principal_kind='AGENT' AND revoked_at IS NULL) THEN
  proposal_:=proposal_||jsonb_build_object('agent_id',NEW.principal_id);
  IF b.proposal ? 'agent_id' AND b.proposal->>'agent_id'<>NEW.principal_id::text THEN PERFORM fail('AGENT_AUTHORITY_MISMATCH'); END IF;
 END IF;
 IF cardinality(scope_rule_reasons(p.body->'scope_rules',proposal_,clock_timestamp()))>0 OR cardinality(scope_rule_reasons(b.policy_body,proposal_,clock_timestamp()))>0 THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
 IF p.body->'scope_rules'->'required_approval' ? 'model.request' OR b.policy_body->'required_approval' ? 'model.request' THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER scope_rule_model BEFORE INSERT ON agent_model_requests FOR EACH ROW EXECUTE FUNCTION guard_scope_rule_model();

CREATE FUNCTION guard_scope_rule_observation() RETURNS trigger LANGUAGE plpgsql SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE b root_scope_rule_bindings;p policy_versions;proposal_ jsonb;BEGIN
 IF NEW.kind<>'agent.observation_permitted' THEN RETURN NEW; END IF;
 b:=require_scope_rule_root(NEW.tenant_id,NEW.root_id);
 IF b.root_id IS NULL THEN RETURN NEW; END IF;
 SELECT body INTO p.body FROM policy_versions WHERE tenant_id=NEW.tenant_id AND epoch=b.policy_epoch;
 proposal_:=b.proposal||jsonb_build_object('action','task.observe','permission','read','costs',jsonb_build_object('read_calls','1'));
 IF EXISTS(SELECT FROM memberships WHERE tenant_id=NEW.tenant_id AND principal_id=current_principal() AND principal_kind='AGENT' AND revoked_at IS NULL) THEN
  proposal_:=proposal_||jsonb_build_object('agent_id',current_principal());
  IF b.proposal ? 'agent_id' AND b.proposal->>'agent_id'<>current_principal()::text THEN PERFORM fail('AGENT_AUTHORITY_MISMATCH'); END IF;
 END IF;
 IF cardinality(scope_rule_reasons(p.body->'scope_rules',proposal_,clock_timestamp()))>0 OR cardinality(scope_rule_reasons(b.policy_body,proposal_,clock_timestamp()))>0 THEN PERFORM fail('SCOPE_RULES_DENIED'); END IF;
 -- Observations have no approved effect binding. An extra review rule blocks
 -- this path; no fabricated approval/reference can make the read proceed.
 IF (p.body->'scope_rules'->'required_approval') ? (proposal_->>'action') OR b.policy_body->'required_approval' ? (proposal_->>'action') THEN PERFORM fail('APPROVAL_REQUIRED'); END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER scope_rule_observation BEFORE INSERT ON events FOR EACH ROW EXECUTE FUNCTION guard_scope_rule_observation();

DO $$DECLARE table_ text;BEGIN FOREACH table_ IN ARRAY ARRAY['scope_rule_templates','root_scope_rule_bindings'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_row()',table_);
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',table_);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',table_);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=current_tenant()) WITH CHECK (tenant_id=current_tenant())',table_);
 EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',table_);
END LOOP;END$$;
REVOKE ALL ON FUNCTION validate_scope_rules(jsonb),validate_scope_proposal(jsonb),scope_rule_reasons(jsonb,jsonb,timestamptz),scope_rules_read(text,text),scope_rules_command(text,text,jsonb),require_scope_rule_operation(operations),guard_scope_rule_operation(),guard_scope_rule_version(),live_gate(operations,boolean),require_scope_rule_root(uuid,uuid),guard_scope_rule_model(),guard_scope_rule_observation() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION scope_rules_read(text,text),scope_rules_command(text,text,jsonb) TO steerarco_api;
GRANT EXECUTE ON FUNCTION scope_rules_read(text,text) TO steerarco_broker;
INSERT INTO schema_migrations(version) VALUES('018_scope_rules');
COMMIT;
