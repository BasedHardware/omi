-- The ready queue row is the dispatch outbox. Consumer-side holds close its
-- schedule; grant and rollback reopen it with a new fencing token.
ALTER TABLE queue_jobs
    ADD COLUMN dispatch_hold boolean NOT NULL DEFAULT false,
    ADD COLUMN dispatch_started boolean NOT NULL DEFAULT false,
    ADD CHECK (NOT dispatch_hold OR custody_deadline IS NOT NULL);
