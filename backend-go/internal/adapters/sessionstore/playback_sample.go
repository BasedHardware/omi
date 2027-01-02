package sessionstore

import (
	"context"
	"time"
)

// PlaybackSample counts only the indexed sample. Waiting counts eligible
// marked pieces while pull is enabled, independently of saver pod health.
type PlaybackSample struct {
	Unmarked, Expiring, Waiting, CopyNotKept int64
}

// Seek to each UTC hour separately. Apply the LIMIT to raw partial-index
// entries, before any check that can reject them. A run of settled copies
// can hide a piece in its hour, but cannot consume another hour's sample.
// Keep the predicate identical to session_audio_age_cover (migration 030).
const playbackSampleSQL = `WITH sampled AS MATERIALIZED (
 SELECT c.uid,c.session_id,c.written,s.audio_retry_at,COALESCE(s.last_result_at,s.last_chunk_at) AS published,
   (` + audioEligibility + ` ELSE '' END) AS reason
 FROM generate_series(0,336) h(i)
 CROSS JOIN LATERAL (
 SELECT date_trunc('hour',$1::timestamptz,'UTC') - h.i * interval '1 hour' AS start
 ) hours
 CROSS JOIN LATERAL (
 SELECT c.uid,c.session_id,c.state,c.result,c.metadata,c.result_revision,c.staging_purge_at,c.settled_at,
   c.object_uri,c.audio_state,` + copyWritten + ` AS written
 FROM session_chunks c
 WHERE c.state='complete' AND c.result IS NOT NULL AND c.object_uri IS NOT NULL
 AND c.staging_purge_at IS NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
 AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))
 AND ` + copyWritten + ` >= hours.start AND ` + copyWritten + ` < hours.start + interval '1 hour'
 AND ` + copyWritten + ` > $2 AND ` + copyWritten + ` <= $1
 ORDER BY written LIMIT 16
 ) c
 CROSS JOIN LATERAL (
 SELECT uid,session_id,kind,conversation_id,target_conversation_id,flushed,deleted_at,empty_at,
    audio_retry_at,last_result_at,last_chunk_at
 FROM sessions WHERE uid=c.uid AND session_id=c.session_id LIMIT 1
 ) s
 )
 SELECT count(DISTINCT (uid,session_id)) FILTER (WHERE reason='' AND audio_retry_at IS NULL
    AND published>$1-interval '336 hours' AND published<=$1),
 count(*) FILTER (WHERE reason='' AND written<=$3),
 count(*) FILTER (WHERE reason='' AND audio_retry_at IS NOT NULL),
 count(*) FILTER (WHERE reason='copy_not_kept')
 FROM sampled`

// PlaybackSample measures gaps independently of the saver. Use the bucket
// limit at each end of the warning window, including the step down to seven days.
func (s *Store) PlaybackSample(ctx context.Context, now time.Time) (PlaybackSample, error) {
	var sample PlaybackSample
	err := s.pool.QueryRow(ctx, playbackSampleSQL, now, oldestAudio(now), oldestAudio(now.Add(48*time.Hour))).Scan(&sample.Unmarked, &sample.Expiring, &sample.Waiting, &sample.CopyNotKept)
	if !s.AudioPull {
		sample.Waiting = 0
	}
	return sample, err
}
