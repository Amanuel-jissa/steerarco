-- Preserve a newer cancellation when a legacy attempt settles, reclaim storage
-- allocation when the janitor finishes a deletion, let the janitor enumerate
-- garbage-collection candidates, and index the hot authority/accounting paths.
-- Additive: no applied migration is edited, no authority is widened.
BEGIN;
SET search_path=steerarco,pg_catalog;

-- 1. Audit finding I03. A legacy (non-connected) finish overwrote a newer task
-- cancellation with SUCCEEDED/QUIESCENT or FAILED/QUIESCENT. Connected roots have
-- preserved cancellation since 019; the same rule now applies to every root.
-- Cancellation is terminal (cancel refuses SUCCEEDED/FAILED roots and records
-- 'task.cancel'), so the event proves the root was cancelled before this
-- settlement. The root row is already locked by the kernel's ranked lock chain
-- inside this transaction; no lock is taken out of order. The operation's own
-- state, receipt and ledger settlement are unchanged: the effect happened.
CREATE OR REPLACE FUNCTION kernel_command(route text,command_key text,p jsonb) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE response jsonb; r uuid;
BEGIN
 IF p ? 'operation_id' AND route IN('approve','reserve','commit','attempt','finish','recover','cancel_operation','replay') AND EXISTS(SELECT FROM operations WHERE tenant_id=current_tenant() AND operation_id=(p->>'operation_id')::uuid AND manifest->>'schema_version'='steerarco.connected_action/1') THEN
  IF route='replay' THEN PERFORM fail('OUTCOME_UNKNOWN'); END IF;
  RETURN connected_execution_command(route,command_key,p);
 END IF;
 response:=kernel_command_pre_connected(route,command_key,p);
 IF route='finish' AND p ? 'operation_id' THEN
  SELECT root_id INTO r FROM operations WHERE tenant_id=current_tenant() AND operation_id=(p->>'operation_id')::uuid;
  IF r IS NOT NULL AND EXISTS(SELECT FROM events WHERE tenant_id=current_tenant() AND root_id=r AND kind='task.cancel') THEN
   UPDATE roots SET lifecycle='STOP_REQUESTED',outcome='CANCELLED'
    WHERE tenant_id=current_tenant() AND root_id=r AND (lifecycle<>'STOP_REQUESTED' OR outcome<>'CANCELLED');
  END IF;
 END IF;
 RETURN response;
END$$;

-- 2. Audit finding I02. Registration adds each resource's bytes (plus the
-- 28-byte AES-GCM framing for a BLOB) to storage_quotas.allocated, but deletion
-- never subtracted them, so every tenant's 64 MiB default eventually filled
-- permanently and blocked all new staging (STORAGE_QUOTA_EXCEEDED).
CREATE OR REPLACE FUNCTION complete_deletion(id uuid,generation uuid,f bigint) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
DECLARE r dependency_resources;
BEGIN
 PERFORM store_role('steerarco_janitor');
 UPDATE dependency_resources SET state='DELETED' WHERE tenant_id=current_tenant() AND resource_id=id AND storage_generation=generation AND deletion_fence=f AND state='DELETING' RETURNING * INTO r;
 IF FOUND THEN
  UPDATE deletion_jobs SET completed_at=clock_timestamp() WHERE tenant_id=current_tenant() AND resource_id=id AND fence=f;
  UPDATE storage_quotas SET allocated=greatest(allocated-(r.byte_length+CASE WHEN r.kind='BLOB' THEN 28 ELSE 0 END),0)
   WHERE tenant_id=current_tenant();
 END IF;
END$$;

-- 3. Specification R25 requires dependency-aware cleanup, but nothing ever
-- called mark_for_delete. This read-only listing finds LIVE resources whose
-- retention expired and that nothing protects: no active pin, no document
-- version, no operation payload, no obligation snapshot/key and no live
-- dependent resource. mark_for_delete and its trigger still re-check every
-- condition under the resource lock, so a race only causes a skipped candidate.
CREATE FUNCTION garbage_collection_candidates(batch_size integer) RETURNS TABLE(tenant_id uuid,resource_id uuid)
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=steerarco,pg_catalog,pg_temp AS $$
BEGIN
 PERFORM store_role('steerarco_janitor');
 IF batch_size IS NULL OR batch_size<1 OR batch_size>1000 THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 RETURN QUERY SELECT r.tenant_id,r.resource_id FROM dependency_resources r
  WHERE r.state='LIVE' AND r.retain_until IS NOT NULL AND r.retain_until<=clock_timestamp()
   AND NOT EXISTS(SELECT FROM dependency_pins x WHERE x.tenant_id=r.tenant_id AND x.resource_id=r.resource_id AND x.active)
   AND NOT EXISTS(SELECT FROM versions x WHERE x.tenant_id=r.tenant_id AND x.blob_resource_id=r.resource_id)
   AND NOT EXISTS(SELECT FROM operations x WHERE x.tenant_id=r.tenant_id AND x.payload_resource_id=r.resource_id)
   AND NOT EXISTS(SELECT FROM obligations x WHERE x.tenant_id=r.tenant_id AND (x.snapshot_resource_id=r.resource_id OR x.key_resource_id=r.resource_id))
   AND NOT EXISTS(SELECT FROM resource_dependencies d JOIN dependency_resources x ON x.tenant_id=d.tenant_id AND x.resource_id=d.resource_id
                  WHERE d.tenant_id=r.tenant_id AND d.dependency_id=r.resource_id AND x.state<>'DELETED')
  ORDER BY r.retain_until,r.tenant_id,r.resource_id LIMIT batch_size;
END$$;
REVOKE ALL ON FUNCTION garbage_collection_candidates(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION garbage_collection_candidates(integer) TO steerarco_janitor;

-- 4. Indexes for paths that previously scanned whole tenants on every call:
-- the worker's 4 Hz outbox/eligibility polls, per-operation approval/receipt/
-- review/ticket/node lookups in commands and snapshots, and the deletion
-- protection checks above (also used by the protect_resource trigger).
CREATE INDEX outbox_pending ON outbox(tenant_id) WHERE published_at IS NULL;
CREATE INDEX operations_active_state ON operations(tenant_id,state) WHERE state IN('DISPATCH_COMMITTED','ATTEMPT_STARTED','OUTCOME_UNKNOWN');
CREATE INDEX approvals_operation ON approvals(tenant_id,operation_id);
CREATE INDEX receipts_operation ON receipts(tenant_id,operation_id);
CREATE INDEX review_challenges_operation ON review_challenges(tenant_id,operation_id);
CREATE INDEX tickets_operation ON tickets(tenant_id,operation_id);
CREATE INDEX node_executions_operation ON node_executions(tenant_id,operation_id);
CREATE INDEX dependency_pins_active_resource ON dependency_pins(tenant_id,resource_id) WHERE active;
CREATE INDEX versions_blob ON versions(tenant_id,blob_resource_id);
CREATE INDEX operations_payload ON operations(tenant_id,payload_resource_id);
CREATE INDEX resource_dependencies_dependency ON resource_dependencies(tenant_id,dependency_id);
CREATE INDEX obligations_snapshot ON obligations(tenant_id,snapshot_resource_id);
CREATE INDEX obligations_key ON obligations(tenant_id,key_resource_id);
CREATE INDEX dependency_resources_retention ON dependency_resources(retain_until) WHERE state='LIVE';

INSERT INTO schema_migrations(version) VALUES('022_settlement_storage_hardening');
COMMIT;
