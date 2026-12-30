ALTER TABLE control ADD COLUMN p3_active        boolean GENERATED ALWAYS AS ((doc->>'p3_active')::boolean) STORED;
ALTER TABLE control ADD COLUMN p3_service       float8 GENERATED ALWAYS AS ((doc->>'p3_service')::float8) STORED;
ALTER TABLE control ADD COLUMN p3_batch_at      float8 GENERATED ALWAYS AS ((doc->>'p3_batch_available_at')::float8) STORED;
ALTER TABLE control ADD COLUMN p3_live_at       float8 GENERATED ALWAYS AS ((doc->>'p3_live_available_at')::float8) STORED;
CREATE INDEX control_p3_batch ON control (namespace, p3_service, p3_batch_at, key) WHERE p3_active;
CREATE INDEX control_p3_live  ON control (namespace, p3_service, p3_live_at, key)  WHERE p3_active;
