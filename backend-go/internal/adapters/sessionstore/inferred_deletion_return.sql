-- Operator SQL: takes back a deletion that nobody asked for. A publication did not find the card of a recording and
-- marked it deleted (session_privacy_purges.inferred), the cleanup then read the card alive and waits with 'restore'.
-- Nothing else ever clears that mark. The README says when to use this, under "A deletion nobody asked for".
--
-- Run it on one card, in one transaction, as the role that owns the tables, with both names bound first:
--   BEGIN;
--   SELECT set_config('omi.uid', '<owner>', true), set_config('omi.conversation', '<card>', true);
--   \i inferred_deletion_return.sql
--   COMMIT;
-- It refuses, and changes nothing, unless the cleanup itself read the card alive within the last hour and nothing else
-- closes the recording: a deletion notice, cloud sync off, an account deletion, a retention block or a handback.
--
-- What comes back is every piece that ended after the mark and still names its audio. The person pays once: no closed
-- piece was ever counted, so it is counted when it completes, and only the month's reserved seconds are taken again.
-- We pay a second time for a piece whose reply was thrown away.
DO $return$
DECLARE
	owner constant text := current_setting('omi.uid');
	card constant text := current_setting('omi.conversation');
	marked timestamptz;
	named text[];
	keys text[];
	ended bigint;
BEGIN
	PERFORM set_config('lock_timeout', '5s', true);
	-- Uploads, notices and the cleanup of this owner wait for the end of this transaction. Then the locks go in the order
	-- of every other writer (README, "Lock order"), and each statement reads what the locks before it made certain.
	PERFORM pg_advisory_xact_lock(hashtextextended(owner, 118734921));
	PERFORM FROM queue_tenants WHERE uid = owner FOR NO KEY UPDATE;
	PERFORM FROM sessions WHERE uid = owner AND card IN (session_id, conversation_id, target_conversation_id)
		ORDER BY closed_at IS NULL, session_id FOR NO KEY UPDATE;
	SELECT enqueued_at INTO marked FROM session_privacy_purges
		WHERE uid = owner AND conversation_id = card AND card <> '' AND inferred AND fenced_at IS NULL AND finished_at IS NULL
			AND wait_reason = 'restore' AND retry_at > clock_timestamp()
		FOR UPDATE;
	IF NOT FOUND THEN
		RAISE EXCEPTION 'refused: no inferred deletion of this card that the cleanup read alive within the last hour';
	END IF;
	named := ARRAY(SELECT session_id FROM sessions WHERE uid = owner AND card IN (session_id, conversation_id, target_conversation_id));
	IF EXISTS (SELECT FROM session_owner_privacy WHERE uid = owner AND (refused OR deleting OR purge_staging)) THEN
		RAISE EXCEPTION 'refused: the owner turned cloud sync off or is deleting the account';
	END IF;
	IF EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid = owner AND p.conversation_id <> card AND (p.conversation_id = ''
			OR EXISTS (SELECT FROM sessions s WHERE s.uid = owner AND s.session_id = ANY (named)
				AND p.conversation_id IN (s.session_id, s.conversation_id, s.target_conversation_id)))) THEN
		RAISE EXCEPTION 'refused: another deletion covers this recording';
	END IF;
	IF EXISTS (SELECT FROM session_record_retention r JOIN sessions s ON s.uid = r.uid
			WHERE r.uid = owner AND r.blocked AND s.session_id = ANY (named)
				AND r.conversation_id IN (s.session_id, s.conversation_id, s.target_conversation_id)) THEN
		RAISE EXCEPTION 'refused: retention blocks this recording';
	END IF;
	IF EXISTS (SELECT FROM session_engine_seals e JOIN session_chunks c ON c.uid = e.uid
			WHERE e.uid = owner AND c.session_id = ANY (named)
				AND e.sealed_through >= COALESCE((c.metadata->>'engine_epoch')::bigint, 1)) THEN
		RAISE EXCEPTION 'refused: this recording was handed back to Python';
	END IF;

	PERFORM FROM session_chunks WHERE uid = owner AND session_id = ANY (named) ORDER BY chunk_key FOR NO KEY UPDATE;
	keys := ARRAY(SELECT chunk_key FROM session_chunks WHERE uid = owner AND session_id = ANY (named)
		AND state = 'failed' AND settled_at >= marked AND result IS NULL AND result_revision IS NULL
		AND object_uri <> '' AND staging_purge_at IS NULL AND staging_purge_if_refused_at IS NULL
		AND NOT COALESCE(metadata ?| ARRAY['journal_generation','journal_content','hold_content'], false));
	SELECT count(*) INTO ended FROM session_chunks WHERE uid = owner AND session_id = ANY (named)
		AND state = 'failed' AND settled_at >= marked;

	IF EXISTS (SELECT FROM session_chunks WHERE uid = owner AND chunk_key = ANY (keys)
			AND metadata ? 'free_settled' AND metadata ? 'free_reserved' AND NULLIF(metadata->>'free_period','') IS NULL) THEN
		RAISE EXCEPTION 'refused: missing reservation period';
	END IF;
	DELETE FROM session_privacy_purges WHERE uid = owner AND conversation_id = card;
	UPDATE sessions SET deleted_at = NULL, last_chunk_at = clock_timestamp() WHERE uid = owner AND session_id = ANY (named);
	-- A held piece keeps its hold and its deadline. A paid Soniox job is resumed only while the sweep will leave it alone.
	UPDATE session_chunks c SET state = 'pending', attempts = 0, paid = false, reservation = NULL, reserved_at = NULL,
			lease_until = NULL, authorized_at = NULL, settled_at = NULL,
			metadata = CASE WHEN EXISTS (SELECT FROM soniox_staging j WHERE j.path = c.metadata->>'vendor_job'
				AND j.retry_at > clock_timestamp() + interval '2 minutes') THEN c.metadata ELSE c.metadata - 'vendor_job' END - 'failure_reason' - 'second_error_due',
			-- A piece that waited a day for its last try has its tries back, so it goes now.
			ready_at = CASE WHEN c.metadata ? 'second_error_due' THEN clock_timestamp() ELSE c.ready_at END
		WHERE c.uid = owner AND c.chunk_key = ANY (keys);
	INSERT INTO owner_usage(uid) VALUES (owner) ON CONFLICT DO NOTHING;
	-- A closed piece gave its seconds back if the month was corrected since. One that still holds them takes nothing.
	WITH again AS (
		UPDATE session_chunks SET metadata = metadata - 'free_settled'
			WHERE uid = owner AND chunk_key = ANY (keys) AND metadata ? 'free_settled' AND metadata ? 'free_reserved'
			RETURNING metadata->>'free_period' AS period, (metadata->>'free_reserved')::float8 AS seconds)
	INSERT INTO session_audio_reservations(uid, request_key, period, state, seconds)
		SELECT owner, 'monthly:' || period, period, 'processing', sum(seconds) FROM again GROUP BY period
		ON CONFLICT (uid, request_key) DO UPDATE SET seconds = session_audio_reservations.seconds + excluded.seconds;
	RAISE NOTICE 'returned % recordings and % pieces, % pieces stay failed', cardinality(named), cardinality(keys), ended - cardinality(keys);
END
$return$;
