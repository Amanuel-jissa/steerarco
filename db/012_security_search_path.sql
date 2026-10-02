-- Explicit pg_temp LAST prevents temporary relations shadowing trusted kernel tables.
BEGIN;
SET search_path=steerarco,pg_catalog;
DO $$DECLARE routine record;BEGIN
 FOR routine IN SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='steerarco' AND p.prokind='f' LOOP
  EXECUTE format('ALTER FUNCTION %s SET search_path=steerarco,pg_catalog,pg_temp',routine.oid::regprocedure);
 END LOOP;
END $$;
INSERT INTO schema_migrations(version) VALUES('012_security_search_path');
COMMIT;
