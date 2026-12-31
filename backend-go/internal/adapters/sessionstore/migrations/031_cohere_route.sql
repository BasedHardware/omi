-- Optional: the Cohere GPU lane stays closed until this is installed. Install manually.
-- NOT VALID skips the table scan. Every stored route already satisfies the narrower check.
ALTER TABLE session_chunks DROP CONSTRAINT session_chunks_route_check;
ALTER TABLE session_chunks ADD CONSTRAINT session_chunks_route_check
    CHECK (route IN ('gpu','modulate','soniox','cohere')) NOT VALID;

-- One row shared by every workerd replica.
CREATE TABLE cohere_lane (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    pulled_at timestamptz NOT NULL DEFAULT '-infinity',
    failures integer NOT NULL DEFAULT 0,
    closed_until timestamptz NOT NULL DEFAULT '-infinity'
);
INSERT INTO cohere_lane DEFAULT VALUES;
