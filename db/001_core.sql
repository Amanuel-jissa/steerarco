-- SteerArco 1.1 candidate. Structural starting migration, NOT the production
-- authorization implementation. Execute only in a fresh development database.
-- All runtime mutations must use reviewed command procedures with the ranked
-- lock protocol in specification sections 21-30. No runtime grants are issued.
BEGIN;
CREATE SCHEMA steerarco;
SET search_path = steerarco, pg_catalog;
CREATE DOMAIN digest256 AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
CREATE TYPE operation_state AS ENUM ('PROPOSED','RESERVED','DISPATCH_COMMITTED',
 'ATTEMPT_STARTED','SUCCEEDED','FAILED_NO_EFFECT','OUTCOME_UNKNOWN',
 'CANCELLED_NO_ATTEMPT','CONSERVATIVE_SPENT');
CREATE TYPE obligation_state AS ENUM ('PREPARED','ACTIVE','RESTORING','CONFLICT',
 'EXPIRED_NEEDS_REVIEW','RETAINED','RESTORED','CLOSED_NO_WRITE','CLOSED_SUCCESS','ABANDONED_BY_OWNER');
CREATE TYPE resource_state AS ENUM ('LIVE','DELETING','DELETED');
CREATE TYPE reservation_state AS ENUM ('HELD','SETTLED','RELEASED');
CREATE TABLE tenants (
 tenant_id uuid PRIMARY KEY, policy_epoch bigint NOT NULL CHECK(policy_epoch>0),
 stopped boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE policy_versions (
 tenant_id uuid NOT NULL REFERENCES tenants, epoch bigint NOT NULL CHECK(epoch>0),
 body jsonb NOT NULL, digest digest256 NOT NULL, effective_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,epoch));
ALTER TABLE tenants ADD CONSTRAINT current_policy FOREIGN KEY(tenant_id,policy_epoch)
 REFERENCES policy_versions(tenant_id,epoch) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE memberships (
 tenant_id uuid NOT NULL REFERENCES tenants, principal_id uuid NOT NULL,
 principal_kind text NOT NULL CHECK(principal_kind IN ('HUMAN','AGENT','SERVICE')),
 role text NOT NULL, entitlement jsonb NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 revoked_at timestamptz, PRIMARY KEY(tenant_id,principal_id,role));
CREATE TABLE domain_versions (
 tenant_id uuid NOT NULL REFERENCES tenants, digest digest256 NOT NULL,
 package_name text NOT NULL, version text NOT NULL, manifest jsonb NOT NULL,
 enabled boolean NOT NULL DEFAULT false, quarantined boolean NOT NULL DEFAULT false,
 PRIMARY KEY(tenant_id,digest));
CREATE TABLE connector_configs (
 tenant_id uuid NOT NULL REFERENCES tenants, connector_id uuid NOT NULL,
 config_revision bigint NOT NULL CHECK(config_revision>0), config_digest digest256 NOT NULL,
 adapter_digest digest256 NOT NULL, capabilities jsonb NOT NULL, secret_ref text NOT NULL,
 enabled boolean NOT NULL DEFAULT false, PRIMARY KEY(tenant_id,connector_id,config_revision));
CREATE TABLE roots (
 tenant_id uuid NOT NULL REFERENCES tenants, root_id uuid NOT NULL, owner_id uuid NOT NULL,
 current_revision bigint NOT NULL CHECK(current_revision>0), root_scope_id uuid NOT NULL,
 lifecycle text NOT NULL CHECK(lifecycle IN ('DRAFT','CONFIRMED','RUNNING','PAUSED_REVIEW','PAUSED_EVIDENCE','STOP_REQUESTED','QUIESCENT')),
 outcome text NOT NULL CHECK(outcome IN ('UNDECIDED','SUCCEEDED','FAILED','CANCELLED')),
 health_flags text[] NOT NULL DEFAULT '{}', deadline timestamptz NOT NULL, next_event_seq bigint NOT NULL DEFAULT 1 CHECK(next_event_seq>0),
 PRIMARY KEY(tenant_id,root_id));
CREATE TABLE contract_revisions (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,revision bigint NOT NULL CHECK(revision>0),
 body jsonb NOT NULL,digest digest256 NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(tenant_id,root_id,revision), FOREIGN KEY(tenant_id,root_id) REFERENCES roots);
ALTER TABLE roots ADD CONSTRAINT current_contract FOREIGN KEY(tenant_id,root_id,current_revision)
 REFERENCES contract_revisions DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE confirmations (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,revision bigint NOT NULL,
 actor_id uuid NOT NULL,challenge_digest digest256 NOT NULL,contract_digest digest256 NOT NULL,
 confirmed_at timestamptz NOT NULL,PRIMARY KEY(tenant_id,root_id,revision),
 UNIQUE(tenant_id,challenge_digest),FOREIGN KEY(tenant_id,root_id,revision) REFERENCES contract_revisions);
CREATE TABLE scopes (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,scope_id uuid NOT NULL,parent_scope_id uuid,
 depth smallint NOT NULL CHECK(depth BETWEEN 0 AND 4),principal_id uuid NOT NULL,
 scope_body jsonb NOT NULL,revoked_at timestamptz,
 PRIMARY KEY(tenant_id,scope_id),UNIQUE(tenant_id,root_id,scope_id),
 FOREIGN KEY(tenant_id,root_id) REFERENCES roots,
 FOREIGN KEY(tenant_id,root_id,parent_scope_id) REFERENCES scopes(tenant_id,root_id,scope_id) DEFERRABLE,
 CHECK((depth=0 AND parent_scope_id IS NULL) OR (depth>0 AND parent_scope_id IS NOT NULL)),
 CHECK(parent_scope_id IS NULL OR parent_scope_id<>scope_id));
-- Procedure must enforce parent.depth + 1, acyclicity, exact root scope and subset.
ALTER TABLE roots ADD CONSTRAINT root_scope FOREIGN KEY(tenant_id,root_id,root_scope_id)
 REFERENCES scopes(tenant_id,root_id,scope_id) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE budgets (
 tenant_id uuid NOT NULL,scope_id uuid NOT NULL,dimension text NOT NULL
 CHECK(dimension IN ('read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes')),
 approved bigint NOT NULL CHECK(approved>=0),spent bigint NOT NULL DEFAULT 0 CHECK(spent>=0),
 held bigint NOT NULL DEFAULT 0 CHECK(held>=0),revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 PRIMARY KEY(tenant_id,scope_id,dimension),FOREIGN KEY(tenant_id,scope_id) REFERENCES scopes,
 CHECK(spent<=approved),CHECK(held<=approved-spent));
-- Tenant service quota is additional, not a fabricated root scope.
CREATE TABLE tenant_quotas (
 tenant_id uuid NOT NULL REFERENCES tenants,dimension text NOT NULL,
 approved bigint NOT NULL CHECK(approved>=0),spent bigint NOT NULL DEFAULT 0 CHECK(spent>=0),
 held bigint NOT NULL DEFAULT 0 CHECK(held>=0),PRIMARY KEY(tenant_id,dimension),
 CHECK(spent<=approved),CHECK(held<=approved-spent));
CREATE TABLE evidence (
 tenant_id uuid NOT NULL REFERENCES tenants,evidence_id uuid NOT NULL,body jsonb NOT NULL,
 digest digest256 NOT NULL,writer_id text NOT NULL,expires_at timestamptz NOT NULL,
 invalidated_at timestamptz,PRIMARY KEY(tenant_id,evidence_id));
CREATE TABLE evidence_manifests (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,digest digest256 NOT NULL,body jsonb NOT NULL,
 PRIMARY KEY(tenant_id,digest),FOREIGN KEY(tenant_id,root_id) REFERENCES roots);
CREATE TABLE semantic_manifests (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,plan_id uuid NOT NULL,revision bigint NOT NULL CHECK(revision>0),
 digest digest256 NOT NULL,contract_revision bigint NOT NULL,domain_digest digest256 NOT NULL,
 evidence_digest digest256 NOT NULL,
 body jsonb NOT NULL,PRIMARY KEY(tenant_id,plan_id,revision),UNIQUE(tenant_id,digest),
 FOREIGN KEY(tenant_id,root_id,contract_revision) REFERENCES contract_revisions,
 FOREIGN KEY(tenant_id,domain_digest) REFERENCES domain_versions,
 FOREIGN KEY(tenant_id,evidence_digest) REFERENCES evidence_manifests(tenant_id,digest));
CREATE TABLE layouts (
 tenant_id uuid NOT NULL,semantic_digest digest256 NOT NULL,revision bigint NOT NULL CHECK(revision>0),
 body jsonb NOT NULL,PRIMARY KEY(tenant_id,semantic_digest,revision),
 FOREIGN KEY(tenant_id,semantic_digest) REFERENCES semantic_manifests(tenant_id,digest));
CREATE TABLE validation_reports (
 tenant_id uuid NOT NULL,report_id uuid NOT NULL,semantic_digest digest256 NOT NULL,
 status text NOT NULL CHECK(status IN ('VALID','CONDITIONAL','INVALID')),
 input_digest digest256 NOT NULL,report jsonb NOT NULL,PRIMARY KEY(tenant_id,report_id),
 FOREIGN KEY(tenant_id,semantic_digest) REFERENCES semantic_manifests(tenant_id,digest));
CREATE TABLE effect_slots (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,slot_name text NOT NULL,
 active_generation bigint NOT NULL CHECK(active_generation>0),
 PRIMARY KEY(tenant_id,root_id,slot_name),FOREIGN KEY(tenant_id,root_id) REFERENCES roots);
CREATE TABLE dependency_resources (
 tenant_id uuid NOT NULL REFERENCES tenants,resource_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind IN ('BLOB','KEY_VERSION','VERSION_METADATA','DECODER_PACKAGE')),
 storage_generation uuid NOT NULL,storage_locator text NOT NULL,digest digest256 NOT NULL,
 byte_length bigint NOT NULL CHECK(byte_length>=0),state resource_state NOT NULL DEFAULT 'LIVE',
 deletion_fence bigint NOT NULL DEFAULT 0 CHECK(deletion_fence>=0),verified_at timestamptz,
 retain_until timestamptz,PRIMARY KEY(tenant_id,resource_id),UNIQUE(tenant_id,storage_generation));
CREATE TABLE operations (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,scope_id uuid NOT NULL,operation_id uuid NOT NULL,
 mode text NOT NULL CHECK(mode IN ('FORWARD','RECOVERY','OBSERVATION')),reconciles_operation_id uuid,
 slot_name text NOT NULL,generation bigint NOT NULL CHECK(generation>0),node_id uuid NOT NULL,
 action_digest digest256 NOT NULL,contract_revision bigint NOT NULL,plan_revision bigint NOT NULL,
 policy_epoch bigint NOT NULL,request_digest digest256 NOT NULL,binding_digest digest256 NOT NULL,
 payload_resource_id uuid NOT NULL,adapter_config_digest digest256 NOT NULL,
 provider_key text NOT NULL CHECK(length(provider_key)<=256),state operation_state NOT NULL,
 fence bigint NOT NULL DEFAULT 0 CHECK(fence>=0),attempt_count bigint NOT NULL DEFAULT 0 CHECK(attempt_count>=0),
 dispatch_committed_at timestamptz,first_attempt_at timestamptz,retry_until timestamptz NOT NULL,
 lease_owner uuid,lease_expires_at timestamptz,
 PRIMARY KEY(tenant_id,operation_id),FOREIGN KEY(tenant_id,reconciles_operation_id) REFERENCES operations,
 UNIQUE(tenant_id,root_id,slot_name,generation),
 UNIQUE(tenant_id,adapter_config_digest,provider_key),
 FOREIGN KEY(tenant_id,root_id,scope_id) REFERENCES scopes(tenant_id,root_id,scope_id),
 FOREIGN KEY(tenant_id,root_id,slot_name) REFERENCES effect_slots,
 FOREIGN KEY(tenant_id,root_id,contract_revision) REFERENCES contract_revisions,
 FOREIGN KEY(tenant_id,payload_resource_id) REFERENCES dependency_resources,
 CHECK((attempt_count=0 AND first_attempt_at IS NULL) OR (attempt_count>0 AND first_attempt_at IS NOT NULL)));
CREATE TABLE review_challenges (
 tenant_id uuid NOT NULL,review_id uuid NOT NULL,operation_id uuid NOT NULL,
 binding_digest digest256 NOT NULL,nonce_digest digest256 NOT NULL,expires_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,review_id),UNIQUE(tenant_id,nonce_digest),
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE approvals (
 tenant_id uuid NOT NULL,approval_id uuid NOT NULL,review_id uuid NOT NULL,operation_id uuid NOT NULL,
 actor_id uuid NOT NULL,binding_digest digest256 NOT NULL,decision text NOT NULL CHECK(decision IN ('APPROVE','DENY')),
 policy_epoch bigint NOT NULL,entitlement_revision bigint NOT NULL,approved_at timestamptz NOT NULL,
 commit_before timestamptz NOT NULL,retry_until timestamptz NOT NULL,max_attempts bigint NOT NULL CHECK(max_attempts>=0),
 max_request_bytes bigint NOT NULL CHECK(max_request_bytes>=0),
 PRIMARY KEY(tenant_id,approval_id),UNIQUE(tenant_id,review_id),
 FOREIGN KEY(tenant_id,review_id) REFERENCES review_challenges,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE tickets (
 tenant_id uuid NOT NULL,ticket_id uuid NOT NULL,operation_id uuid NOT NULL,
 secret_digest digest256 NOT NULL,expires_at timestamptz NOT NULL,state text NOT NULL CHECK(state IN ('UNUSED','CONSUMED','REVOKED')),
 PRIMARY KEY(tenant_id,ticket_id),UNIQUE(secret_digest),FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE documents (
 tenant_id uuid NOT NULL REFERENCES tenants,document_id uuid NOT NULL,client_id uuid NOT NULL,
 head_version_id uuid,acl_revision bigint NOT NULL CHECK(acl_revision>0),label jsonb NOT NULL,
 PRIMARY KEY(tenant_id,document_id));
CREATE TABLE versions (
 tenant_id uuid NOT NULL,document_id uuid NOT NULL,version_id uuid NOT NULL,
 blob_resource_id uuid NOT NULL,predecessor_id uuid,operation_id uuid,
 PRIMARY KEY(tenant_id,document_id,version_id),UNIQUE(tenant_id,version_id),UNIQUE(tenant_id,operation_id),
 FOREIGN KEY(tenant_id,document_id) REFERENCES documents,
 FOREIGN KEY(tenant_id,document_id,predecessor_id) REFERENCES versions DEFERRABLE,
 FOREIGN KEY(tenant_id,blob_resource_id) REFERENCES dependency_resources,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
ALTER TABLE documents ADD CONSTRAINT document_head FOREIGN KEY(tenant_id,document_id,head_version_id)
 REFERENCES versions DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE obligations (
 tenant_id uuid NOT NULL,obligation_id uuid NOT NULL,root_id uuid NOT NULL,scope_id uuid NOT NULL,
 target_document_id uuid NOT NULL,original_version_id uuid NOT NULL,snapshot_resource_id uuid NOT NULL,
 key_resource_id uuid NOT NULL,forward_operation_id uuid NOT NULL,forward_result_version_id uuid,
 state obligation_state NOT NULL,revision bigint NOT NULL CHECK(revision>0),
 authority_expires_at timestamptz NOT NULL,ordinary_retention_until timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,obligation_id),UNIQUE(tenant_id,forward_operation_id),
 FOREIGN KEY(tenant_id,root_id,scope_id) REFERENCES scopes(tenant_id,root_id,scope_id),
 FOREIGN KEY(tenant_id,target_document_id,original_version_id) REFERENCES versions,
 FOREIGN KEY(tenant_id,target_document_id,forward_result_version_id) REFERENCES versions DEFERRABLE,
 FOREIGN KEY(tenant_id,snapshot_resource_id) REFERENCES dependency_resources,
 FOREIGN KEY(tenant_id,key_resource_id) REFERENCES dependency_resources,
 FOREIGN KEY(tenant_id,forward_operation_id) REFERENCES operations);
CREATE UNIQUE INDEX one_unresolved_target ON obligations(tenant_id,target_document_id)
 WHERE state IN ('PREPARED','ACTIVE','RESTORING','CONFLICT','EXPIRED_NEEDS_REVIEW','RETAINED');
CREATE TABLE reservations (
 tenant_id uuid NOT NULL,reservation_id uuid NOT NULL,operation_id uuid,obligation_id uuid,
 consumed_by_operation_id uuid,scope_id uuid NOT NULL,dimension text NOT NULL,
 quantity bigint NOT NULL CHECK(quantity>=0),state reservation_state NOT NULL,
 PRIMARY KEY(tenant_id,reservation_id),CHECK((operation_id IS NULL)<>(obligation_id IS NULL)),
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,obligation_id) REFERENCES obligations,
 FOREIGN KEY(tenant_id,consumed_by_operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,scope_id,dimension) REFERENCES budgets);
CREATE UNIQUE INDEX op_reservation_once ON reservations(tenant_id,operation_id,scope_id,dimension) WHERE operation_id IS NOT NULL;
CREATE UNIQUE INDEX obligation_reservation_once ON reservations(tenant_id,obligation_id,scope_id,dimension) WHERE obligation_id IS NOT NULL;
CREATE TABLE tenant_reservations (
 tenant_id uuid NOT NULL,reservation_id uuid NOT NULL,operation_id uuid,obligation_id uuid,
 consumed_by_operation_id uuid,dimension text NOT NULL,quantity bigint NOT NULL CHECK(quantity>=0),state reservation_state NOT NULL,
 PRIMARY KEY(tenant_id,reservation_id),CHECK((operation_id IS NULL)<>(obligation_id IS NULL)),
 FOREIGN KEY(tenant_id,dimension) REFERENCES tenant_quotas,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,FOREIGN KEY(tenant_id,obligation_id) REFERENCES obligations,
 FOREIGN KEY(tenant_id,consumed_by_operation_id) REFERENCES operations);
CREATE UNIQUE INDEX tenant_op_hold_once ON tenant_reservations(tenant_id,operation_id,dimension) WHERE operation_id IS NOT NULL;
CREATE UNIQUE INDEX tenant_obligation_hold_once ON tenant_reservations(tenant_id,obligation_id,dimension) WHERE obligation_id IS NOT NULL;
CREATE TABLE dependency_pins (
 tenant_id uuid NOT NULL,pin_id uuid NOT NULL,resource_id uuid NOT NULL,
 operation_id uuid,obligation_id uuid,active boolean NOT NULL DEFAULT true,
 PRIMARY KEY(tenant_id,pin_id),CHECK((operation_id IS NULL)<>(obligation_id IS NULL)),
 FOREIGN KEY(tenant_id,resource_id) REFERENCES dependency_resources,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,
 FOREIGN KEY(tenant_id,obligation_id) REFERENCES obligations);
CREATE UNIQUE INDEX op_pin_once ON dependency_pins(tenant_id,operation_id,resource_id) WHERE operation_id IS NOT NULL;
CREATE UNIQUE INDEX obligation_pin_once ON dependency_pins(tenant_id,obligation_id,resource_id) WHERE obligation_id IS NOT NULL;
CREATE TABLE attempts (
 tenant_id uuid NOT NULL,operation_id uuid NOT NULL,number bigint NOT NULL CHECK(number>0),
 fence bigint NOT NULL CHECK(fence>=0),request_digest digest256 NOT NULL,
 started_at timestamptz NOT NULL,ended_at timestamptz,charged_bytes bigint NOT NULL CHECK(charged_bytes>=0),
 outcome text NOT NULL CHECK(outcome IN ('STARTED','ACCEPTED','NO_EFFECT','UNKNOWN','OBSERVATION')),
 PRIMARY KEY(tenant_id,operation_id,number),FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
CREATE TABLE receipts (
 tenant_id uuid NOT NULL,receipt_id uuid NOT NULL,operation_id uuid NOT NULL,attempt_number bigint NOT NULL,
 kind text NOT NULL CHECK(kind IN ('ACCEPTED','PROVEN_NO_EFFECT','UNKNOWN','OBSERVATION_ONLY')),
 provider_message_id text,evidence jsonb NOT NULL,evidence_digest digest256 NOT NULL,
 PRIMARY KEY(tenant_id,receipt_id),FOREIGN KEY(tenant_id,operation_id,attempt_number) REFERENCES attempts);
CREATE TABLE provider_events (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,provider_event_id text NOT NULL,
 raw_digest digest256 NOT NULL,verified_at timestamptz NOT NULL,receipt_id uuid,
 PRIMARY KEY(tenant_id,connector_id,provider_event_id),FOREIGN KEY(tenant_id,receipt_id) REFERENCES receipts);
CREATE TABLE events (
 tenant_id uuid NOT NULL,root_id uuid NOT NULL,event_id uuid NOT NULL,sequence bigint NOT NULL CHECK(sequence>0),
 kind text NOT NULL,body jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(tenant_id,event_id),UNIQUE(tenant_id,root_id,sequence),FOREIGN KEY(tenant_id,root_id) REFERENCES roots);
CREATE TABLE outbox (
 tenant_id uuid NOT NULL,event_id uuid NOT NULL,published_at timestamptz,
 PRIMARY KEY(tenant_id,event_id),FOREIGN KEY(tenant_id,event_id) REFERENCES events);
CREATE TABLE command_dedup (
 tenant_id uuid NOT NULL REFERENCES tenants,principal_id uuid NOT NULL,route text NOT NULL,
 command_key text NOT NULL,request_digest digest256 NOT NULL,response_reference jsonb NOT NULL,
 PRIMARY KEY(tenant_id,principal_id,route,command_key));
CREATE TABLE resolution_records (
 tenant_id uuid NOT NULL,resolution_id uuid NOT NULL,operation_id uuid,obligation_id uuid,
 actor_id uuid NOT NULL,decision text NOT NULL,evidence jsonb NOT NULL,challenge_digest digest256 NOT NULL,
 PRIMARY KEY(tenant_id,resolution_id),CHECK((operation_id IS NULL)<>(obligation_id IS NULL)),
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations,FOREIGN KEY(tenant_id,obligation_id) REFERENCES obligations);
CREATE TABLE clients (
 tenant_id uuid NOT NULL REFERENCES tenants,client_id uuid NOT NULL,name text NOT NULL,
 catalog_revision bigint NOT NULL CHECK(catalog_revision>0),PRIMARY KEY(tenant_id,client_id));
CREATE TABLE contacts (
 tenant_id uuid NOT NULL,client_id uuid NOT NULL,contact_id uuid NOT NULL,mailbox text NOT NULL,
 revision bigint NOT NULL CHECK(revision>0),PRIMARY KEY(tenant_id,contact_id),
 FOREIGN KEY(tenant_id,client_id) REFERENCES clients);
CREATE TABLE invoice_versions (
 tenant_id uuid NOT NULL,client_id uuid NOT NULL,invoice_id uuid NOT NULL,version_id uuid NOT NULL,
 body jsonb NOT NULL,source_revision text NOT NULL,synced_at timestamptz NOT NULL,approved boolean NOT NULL,
 PRIMARY KEY(tenant_id,client_id,version_id),FOREIGN KEY(tenant_id,client_id) REFERENCES clients);
CREATE TABLE current_invoice_pointer (
 tenant_id uuid NOT NULL,client_id uuid NOT NULL,version_id uuid NOT NULL,catalog_revision bigint NOT NULL,
 completeness_scope jsonb NOT NULL,complete boolean NOT NULL,
 PRIMARY KEY(tenant_id,client_id),FOREIGN KEY(tenant_id,client_id,version_id) REFERENCES invoice_versions);
CREATE TABLE node_executions (
 tenant_id uuid NOT NULL,run_id uuid NOT NULL,plan_id uuid NOT NULL,plan_revision bigint NOT NULL,
 node_id uuid NOT NULL,state text NOT NULL,operation_id uuid,reason_code text,output_bindings jsonb NOT NULL,
 PRIMARY KEY(tenant_id,run_id,node_id,plan_revision),
 FOREIGN KEY(tenant_id,plan_id,plan_revision) REFERENCES semantic_manifests,
 FOREIGN KEY(tenant_id,operation_id) REFERENCES operations);
-- Runtime role setup is intentionally a separate reviewed migration. Enable RLS
-- everywhere; default deny until a narrowly scoped policy/grant is installed.
DO $$ DECLARE r record; BEGIN
 FOR r IN SELECT tablename FROM pg_tables WHERE schemaname='steerarco' LOOP
  EXECUTE format('ALTER TABLE steerarco.%I ENABLE ROW LEVEL SECURITY',r.tablename);
  EXECUTE format('ALTER TABLE steerarco.%I FORCE ROW LEVEL SECURITY',r.tablename);
  EXECUTE format('REVOKE ALL ON steerarco.%I FROM PUBLIC',r.tablename);
 END LOOP;
END $$;
REVOKE ALL ON SCHEMA steerarco FROM PUBLIC;
COMMIT;
-- REQUIRED NEXT: command procedures, immutable-column/transition triggers,
-- tenant-context RLS policies, least-privilege grants, dependency reference
-- lifecycle checks, root/ancestor guards, test migrations and PostgreSQL tests.
-- Merely running this DDL does NOT make the kernel secure or functional.
