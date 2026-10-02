-- SQL conformance implementation of the executable no-number semantic hash profile.
BEGIN;
SET search_path=steerarco,pg_catalog;
CREATE FUNCTION utf16_sort_key(value text) RETURNS bytea LANGUAGE plpgsql IMMUTABLE SET search_path=steerarco,pg_catalog AS $$
DECLARE result text:='';point integer; i integer; BEGIN
 FOR i IN 1..length(value) LOOP
  point:=ascii(substr(value,i,1));
  IF point>65535 THEN point:=point-65536;result:=result||lpad(to_hex(55296+(point>>10)),4,'0')||lpad(to_hex(56320+(point&1023)),4,'0');
  ELSE result:=result||lpad(to_hex(point),4,'0');END IF;
 END LOOP;RETURN decode(result,'hex');
END $$;
CREATE FUNCTION canonical_json(value jsonb,depth integer DEFAULT 0) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path=steerarco,pg_catalog AS $$
DECLARE result text; item record; parts text[]:='{}';BEGIN
 IF depth>96 OR value IS NULL THEN PERFORM fail('INVALID_SCHEMA'); END IF;
 CASE jsonb_typeof(value)
 WHEN 'object' THEN
  FOR item IN SELECT key,val FROM jsonb_each(value) AS entries(key,val) ORDER BY key COLLATE "C" LOOP
   IF octet_length(item.key)<>length(item.key) THEN PERFORM fail('NON_ASCII_KEY'); END IF;
   parts:=array_append(parts,to_jsonb(item.key)::text||':'||canonical_json(item.val,depth+1));
  END LOOP;RETURN '{'||array_to_string(parts,',')||'}';
 WHEN 'array' THEN
  FOR item IN SELECT val FROM jsonb_array_elements(value) AS entries(val) LOOP parts:=array_append(parts,canonical_json(item.val,depth+1));END LOOP;
  RETURN '['||array_to_string(parts,',')||']';
 WHEN 'number' THEN PERFORM fail('NUMERIC_JSON_FORBIDDEN');
 ELSE RETURN value::text;
 END CASE;
END $$;
CREATE FUNCTION normalize_semantic(value jsonb,depth integer DEFAULT 0) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SET search_path=steerarco,pg_catalog AS $$
DECLARE result jsonb;item record;child jsonb;BEGIN
 IF depth>96 THEN PERFORM fail('JSON_DEPTH_LIMIT'); END IF;
 IF jsonb_typeof(value)='object' THEN
  result:='{}';
  FOR item IN SELECT key,val FROM jsonb_each(value) AS entries(key,val) LOOP
   child:=normalize_semantic(item.val,depth+1);
   IF item.key=ANY(ARRAY['to','cc','bcc','client_ids','document_ids','source_fields','allowed_actions','restrictions','provenance','provenance_evidence_ids','source_evidence_ids','evidence_ids','dependencies','review_evidence_ids','trusted_writer_ids','trusted_live_writes','health_flags','unresolved_operation_ids','unresolved_obligation_ids','obligation_ids','required_guards']) AND jsonb_typeof(child)='array' THEN
    SELECT coalesce(jsonb_agg(v ORDER BY utf16_sort_key(canonical_json(v))),'[]') INTO child FROM(SELECT DISTINCT val AS v FROM jsonb_array_elements(child) AS entries(val)) unique_values;
   END IF;
   result:=result||jsonb_build_object(item.key,child);
  END LOOP; RETURN result;
 ELSIF jsonb_typeof(value)='array' THEN
  SELECT coalesce(jsonb_agg(normalize_semantic(val,depth+1) ORDER BY ordinal),'[]') INTO result FROM jsonb_array_elements(value) WITH ORDINALITY AS entries(val,ordinal);RETURN result;
 ELSE RETURN value;
 END IF;
END $$;
CREATE FUNCTION kernel_semantic_digest(kind text,value jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path=steerarco,pg_catalog AS $$BEGIN
 IF kind !~ '^[a-z][a-z0-9_-]*$' THEN PERFORM fail('INVALID_DIGEST_DOMAIN'); END IF;
 RETURN encode(sha256(convert_to('steerarco:'||kind||':1'||chr(10)||canonical_json(normalize_semantic(value)),'UTF8')),'hex');
END $$;
REVOKE ALL ON FUNCTION utf16_sort_key(text),canonical_json(jsonb,integer),normalize_semantic(jsonb,integer),kernel_semantic_digest(text,jsonb) FROM PUBLIC;
INSERT INTO schema_migrations(version) VALUES('006_contract_digests');
COMMIT;
