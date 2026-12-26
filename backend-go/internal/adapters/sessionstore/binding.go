package sessionstore

// bindingKeys tie a chunk to its recording. A second attempt keeps them: a saved
// match is what stops a deleted recording from coming back.
const bindingKeys = "ARRAY['conversation_id','untrusted_capture','recovery_id','source','is_locked','client_device_id','device_target','device_unsaved_since']"

// An explicit target takes precedence. For capture-gap matches, check every
// chunk before choosing the nearest session. An older worker may have mixed
// recordings. Deleted intervals still fence replays during a purge.
const sessionCandidatesSQL = `SELECT session_id,capture_start_s,capture_end_s,kind FROM sessions s
	WHERE uid=$1 AND empty_at IS NULL AND closed_at IS NULL
	  AND journal_generation IS NOT DISTINCT FROM $6::bigint
	  AND (
	    ($4<>'' AND (target_conversation_id=$4 OR conversation_id=$4))
	    OR ($4='' AND kind=$5 AND target_conversation_id=''
	        AND capture_start_s<=$2 AND capture_end_s>=$3
	        AND (deleted_at IS NOT NULL OR (
	            SELECT bool_and(
	                COALESCE(c.metadata->>'source','')=$7
	                AND COALESCE(c.metadata->>'client_device_id','')=$8
	                AND COALESCE((c.metadata->>'is_locked')::boolean,false)=$9
	                AND COALESCE((c.metadata->>'untrusted_capture')::boolean,false)=$10
	                AND (NOT $10 OR ($11<>'' AND COALESCE(c.metadata->>'recovery_id','')=$11))
	                AND NOT COALESCE(c.metadata ? 'returned',false)
	            ) FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
	        ))
	    )
	  )
	ORDER BY (conversation_id=$4) DESC NULLS LAST, session_id`
