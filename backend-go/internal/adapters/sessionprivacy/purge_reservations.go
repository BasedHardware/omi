package sessionprivacy

// A chunk row is the only evidence of what its month's reservation holds for it
// (sessionstore's settleReservedSQL), so the row that goes gives back what it did
// not use: all of it when nothing was transcribed. The amount is
// checked and capped at a chunk's length, so an odd row can never stop a deletion.
const returnReservedSQL = `UPDATE session_audio_reservations r
			SET seconds=GREATEST(0,r.seconds-GREATEST(0,CASE WHEN jsonb_typeof(removed.metadata->'free_reserved')='number' THEN LEAST((removed.metadata->'free_reserved')::numeric,7200)::float8 ELSE 0 END
				-CASE WHEN removed.state='complete' THEN COALESCE(removed.speech_seconds,0) ELSE 0 END))
			FROM removed WHERE r.uid=$1 AND r.request_key='monthly:'||(removed.metadata->>'free_period')
			AND NOT removed.metadata ? 'free_settled'`

// A conversation purge owns the last chance to count a pending file. DELETE
// and the publisher's conditional UPDATE serialize on the same chunk.
const countRemovedSQL = `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 SELECT $1,k||(metadata->>'free_period'),metadata->>'free_period','none',speech_seconds
 FROM removed CROSS JOIN unnest(ARRAY['speech:','metered:','fresh:']) AS k
 WHERE state='complete' AND metadata ? 'speech_due' AND metadata ? 'free_period'
 AND (k<>'fresh:' OR metadata->'fresh'='true'::jsonb)
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=session_audio_reservations.seconds+excluded.seconds`
