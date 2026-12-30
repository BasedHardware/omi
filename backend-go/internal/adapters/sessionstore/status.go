package sessionstore

import (
	"context"
	"encoding/hex"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// UploadStatus describes the current processing state of an upload.
type UploadStatus struct {
	AudioDisposition string        `json:"audio_disposition,omitempty"`
	JobID            string        `json:"job_id"`
	Status           string        `json:"status"`
	Files            int           `json:"total_files"`
	Total            int           `json:"total_segments"`
	Processed        int           `json:"processed_segments"`
	Successful       int           `json:"successful_segments"`
	Failed           int           `json:"failed_segments"`
	SpeechSeconds    *float64      `json:"speech_seconds,omitempty"`
	Lane             string        `json:"lane"`
	PollAfter        int           `json:"poll_after_ms"`
	Reason           string        `json:"reason_code,omitempty"`
	Result           *UploadResult `json:"result,omitempty"`
	// aside counts the chunks a release set aside as already recorded.
	aside int
}

// UploadResult lists the conversations and failure counts for a finished upload.
type UploadResult struct {
	AudioDisposition     string   `json:"audio_disposition,omitempty"`
	SpeechDetectedNoText bool     `json:"speech_detected_no_text,omitempty"`
	New                  []string `json:"new_memories"`
	Updated              []string `json:"updated_memories"`
	Failed               int      `json:"failed_segments"`
	Total                int      `json:"total_segments"`
	Errors               []string `json:"errors"`
}

// Upload handles are unique, so the GIN lookup finds only this upload's
// chunks. Kept apart from the owner filter, the planner cannot instead walk
// every chunk of the owner by uid. queue_tenants.uid has the database
// collation while session_chunks.uid has "C": compare it with the parameter
// so queue_tenants_pkey stays usable.
const statusSQL = `WITH c AS MATERIALIZED (SELECT audio_state,uid,session_id,chunk_key,state,route,kind,result,metadata,result_revision,
			upload_details,ready_at,allowance_deadline,settled_at,authorized_at,object_uri,
			staging_purge_at,staging_purge_if_refused_at,speech_seconds FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT CASE WHEN c.kind='native_record' AND (` + failedRecord + `) THEN 'failed'
        WHEN c.state='complete' AND c.metadata ? 'phone_retry'
		 AND (c.metadata ? 'phone_retry_blocked' OR c.result IS NULL OR COALESCE(c.result_revision,0)<=0 OR s.session_id IS NULL)
		 THEN 'failed' ELSE c.state END,
		COALESCE(s.deleted_at IS NOT NULL,false),COALESCE(s.revision>s.flushed,false),
		c.result IS NOT NULL,COALESCE(c.metadata->'speech_detected_no_text'='true'::jsonb,false),COALESCE(s.conversation_id,''),
		COALESCE(NOT s.live AND s.session_id='bss_'||c.chunk_key,false),
		COALESCE((c.upload_details->($2::text)->>0)::integer,1), COALESCE(c.upload_details->($2::text)->>1,'fresh'),
		` + heldChunk + `, ` + setAside + `, COALESCE(c.speech_seconds,0), ` + byokChunk + `,
		COALESCE(` + expiredHold + ` AND ` + reopenScope + `,false),
		COALESCE(c.audio_state='saved',false),
		COALESCE(c.metadata->'no_speech'='true'::jsonb,false),
		COALESCE(c.metadata->'vendor_skip'='true'::jsonb AND c.metadata ? 'vendor_spans',false)
		FROM c JOIN queue_tenants t ON t.uid=$1 LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		WHERE c.uid=$1`

func count(b bool) int {
	if b {
		return 1
	}
	return 0
}

// Status reads the state of all chunks associated with an admitted upload.
func (s *Store) Status(ctx context.Context, a queue.Admitting, handle string) (UploadStatus, error) {
	if err := a.Err(); err != nil {
		return UploadStatus{}, err
	}
	status := UploadStatus{JobID: handle, Status: "queued", PollAfter: 3000}
	rows, err := s.pool.Query(ctx, statusSQL, a.Tenant(), handle)
	if err != nil {
		return UploadStatus{}, err
	}
	defer rows.Close()
	result := &UploadResult{New: []string{}, Updated: []string{}, Errors: []string{}}
	parked, expired := 0, 0
	speechSeconds := 0.0
	var proof uploadProof
	for rows.Next() {
		var state session.State
		var deleted, dirty, hasResult, noText, creates, held, aside, byok, lapsed, saved, noSpeech, skippedSpeech bool
		var cid string
		var chunkSpeech float64
		if err := rows.Scan(&state, &deleted, &dirty, &hasResult, &noText, &cid, &creates, &status.Files, &status.Lane, &held, &aside, &chunkSpeech, &byok, &lapsed, &saved, &noSpeech, &skippedSpeech); err != nil {
			return UploadStatus{}, err
		}
		if noText && !deleted && state == session.Complete {
			result.SpeechDetectedNoText = true
		}
		proof.add(state, saved, hasResult && !dirty && cid != "", noSpeech && !hasResult && chunkSpeech == 0, noText || skippedSpeech)
		parked += count(held && !deleted)
		expired += count(lapsed && !deleted)
		if !deleted && !byok && published(state, hasResult, dirty, cid) && chunkSpeech > 0 {
			speechSeconds += chunkSpeech
		}
		status.addChunk(result, state, deleted, dirty, hasResult, cid, creates, aside)
	}
	if err := rows.Err(); err != nil {
		return UploadStatus{}, err
	}
	if status.Total == 0 {
		return UploadStatus{}, session.ErrAbsent
	}
	status.finalize(result, speechSeconds, parked, status.waiting())
	proof.apply(&status)
	// Only an upload whose every chunk lapsed unfunded may be sent again as new.
	if status.Status == "failed" && expired == status.Total {
		status.Reason = "allowance_expired"
	}
	return status, nil
}

func published(state session.State, hasResult, dirty bool, cid string) bool {
	return state == session.Complete && (!hasResult || !dirty && cid != "")
}

func (status *UploadStatus) finalize(result *UploadResult, speechSeconds float64, parked, aside int) {
	if status.Processed == status.Total {
		status.Status = "completed"
		if status.Failed == status.Total {
			status.Status = "failed"
		} else if status.Failed > 0 {
			status.Status = "partial_failure"
		}
		status.SpeechSeconds = &speechSeconds
		status.PollAfter = 0
		slices.Sort(result.New)
		slices.Sort(result.Updated)
		result.New, result.Updated = slices.Compact(result.New), slices.Compact(result.Updated)
		result.Updated = slices.DeleteFunc(result.Updated, func(id string) bool {
			_, created := slices.BinarySearch(result.New, id)
			return created
		})
		result.Failed, result.Total = status.Failed, status.Total
		status.Result = result
	} else if status.Processed > 0 {
		status.Status = "processing"
	}
	// A mixed upload keeps polling normally while any other work can progress.
	if held := parked + aside; held > 0 && held+status.Processed == status.Total {
		status.Reason = "allowance_held"
		status.PollAfter = 300000
		// No plan or minutes release a repeat. This is the answer that makes the phone keep its copy
		// without showing the recording as waiting for them.
		if parked == 0 {
			status.Status, status.Reason = "processing", "batch_unit_held"
		}
	}
}

// waiting is how many set-aside chunks keep the upload waiting, so that the phone keeps
// their only other copy. Next to a chunk that failed they fail too: the phone sends an
// upload again only once it is over, and the failed chunk may need that.
func (status *UploadStatus) waiting() int {
	if status.Failed == 0 {
		return status.aside
	}
	status.Failed += status.aside
	status.Processed += status.aside
	status.aside = 0
	return 0
}

func (status *UploadStatus) addChunk(result *UploadResult, state session.State, deleted, dirty, hasResult bool, cid string, creates, aside bool) {
	status.Total++
	switch {
	case aside && !deleted:
		status.aside++
	case deleted || state == session.Failed:
		status.Failed++
		status.Processed++
	case state == session.Silent || published(state, hasResult, dirty, cid):
		status.Successful++
		status.Processed++
		if hasResult && creates {
			result.New = append(result.New, cid)
		} else if hasResult {
			result.Updated = append(result.Updated, cid)
		}
	case state == session.Reserved || state == session.Complete:
		status.Status = "processing"
	}
}

// Check each waiting owner once, then scan up to 64 distinct handles per GIN
// bitmap. Expand the matched chunks' handles before joining so even one busy
// owner's waits can join by equality on the full pair. Include the group since
// a shared chunk can be read in multiple bitmaps. Keep the wide chunk rows
// out of a materialized CTE and collapse equal states before probing sessions.
const finishedSQL = `WITH pairs AS (
			SELECT o.uid,unnest(o.handles) AS handle
			FROM (SELECT uid,array_agg(DISTINCT handle) AS handles
				FROM unnest($1::text[],$2::text[]) AS u(uid,handle) GROUP BY uid) o
			CROSS JOIN LATERAL (SELECT 1 FROM queue_tenants WHERE uid=o.uid LIMIT 1) t),
		w AS MATERIALIZED (
			SELECT uid,handle,(dense_rank() OVER (ORDER BY handle)-1)/64 AS grp FROM pairs),
		c AS (
			SELECT g.grp,unnest(c.upload_ids) AS handle,c.uid,c.session_id,c.state,
				c.allowance_deadline,c.authorized_at,c.result IS NOT NULL AS has_result,c.metadata
			FROM (SELECT grp,array_agg(DISTINCT handle) AS ids FROM w GROUP BY grp) g
			JOIN session_chunks c ON c.upload_ids && g.ids),
		m AS MATERIALIZED (
			SELECT DISTINCT w.uid,w.handle,c.session_id,c.state,` + setAside + ` AS aside,c.has_result
			FROM w JOIN c ON c.grp=w.grp AND c.uid=w.uid AND c.handle=w.handle)
		SELECT m.uid,m.handle,m.state,m.aside,s.deleted_at IS NOT NULL,
			COALESCE(s.revision>s.flushed,false),m.has_result,COALESCE(s.conversation_id,'')
		FROM m
		LEFT JOIN LATERAL (SELECT deleted_at,revision,flushed,conversation_id
			FROM sessions WHERE uid=m.uid AND session_id=m.session_id LIMIT 1) s ON true`

// Upload names one admitted upload of one owner.
type Upload struct{ UID, Handle string }

// Finished returns the uploads whose Status is terminal (completed, partial_failure or
// failed), in one query for every owner. It is a wake for a long poll, not an answer: the
// caller rereads each finished upload with Status inside the owner's tenant scope, which
// applies the erasure fence this cross-owner read does not.
func (s *Store) Finished(ctx context.Context, uploads []Upload) ([]Upload, error) {
	if len(uploads) == 0 {
		return nil, nil
	}
	uids, handles := make([]string, len(uploads)), make([]string, len(uploads))
	for i, u := range uploads {
		uids[i], handles[i] = u.UID, u.Handle
	}
	// The array selectivity estimate on a large table can trigger expensive JIT
	// compilation on every poll. Give SET LOCAL an explicit transaction so
	// PostgreSQL accepts it without a warning and restores jit on rollback.
	var batch pgx.Batch
	batch.Queue("SET LOCAL jit = off")
	statuses := map[Upload]*UploadStatus{}
	batch.Queue(finishedSQL, uids, handles).Query(func(rows pgx.Rows) error {
		for rows.Next() {
			var u Upload
			var state session.State
			var aside, deleted, dirty, hasResult bool
			var cid string
			if err := rows.Scan(&u.UID, &u.Handle, &state, &aside, &deleted, &dirty, &hasResult, &cid); err != nil {
				return err
			}
			status := statuses[u]
			if status == nil {
				status = &UploadStatus{}
				statuses[u] = status
			}
			status.addChunk(&UploadResult{}, state, deleted, dirty, hasResult, cid, false, aside)
		}
		return rows.Err()
	})
	if err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		return tx.SendBatch(ctx, &batch).Close()
	}); err != nil {
		return nil, err
	}
	var finished []Upload
	for _, u := range uploads {
		if status := statuses[u]; status != nil && status.Total > 0 && status.waiting() == 0 && status.Processed == status.Total {
			finished = append(finished, u)
			delete(statuses, u)
		}
	}
	return finished, nil
}

// PartReadback comes from the authenticated edge after decryption. Silent
// cuts have no object and therefore must have neither digest.
type PartReadback struct {
	ID       string `json:"id"`
	Frames   int    `json:"frames"`
	Silent   bool   `json:"silent"`
	Original string `json:"original"`
	Stored   string `json:"stored"`
}

// RecordingDispositions verifies the readback for each planned conversation cut.
func RecordingDispositions(cuts []rules.RecordingCut, proof []PartReadback) ([]string, bool) {
	if proof == nil {
		return nil, true
	} // planning only
	if len(proof) != len(cuts) {
		return nil, false
	}
	states := make([]string, len(cuts))
	for i, c := range cuts {
		p := proof[i]
		if p.ID != c.ID || p.Frames != c.Limit-c.First {
			return nil, false
		}
		if p.Silent {
			if p.Original != "" || p.Stored != "" {
				return nil, false
			}
			states[i] = "silent"
			continue
		}
		if _, err := hex.DecodeString(p.Original); err != nil || len(p.Original) != 64 || p.Stored != p.Original {
			return nil, false
		}
		states[i] = "original_stored"
	}
	return states, true
}

// Count positive evidence per chunk. A completed chunk without text may
// have lost speech, so neither an empty result nor zero billing proves silence.
type uploadProof struct{ saved, covered, silent int }

func (p *uploadProof) add(state session.State, saved, text, noSpeech, heard bool) {
	switch {
	case state == session.Complete && saved:
		p.saved++
	case heard:
		return
	case state == session.Silent || state == session.Complete && noSpeech:
		p.silent++
	case state == session.Complete && text:
		p.covered++
	}
}

func (p *uploadProof) apply(s *UploadStatus) {
	if s.Status != "completed" {
		return
	}
	switch {
	case p.silent == s.Total:
		s.AudioDisposition = "silence_proved"
	case p.saved == s.Total:
		s.AudioDisposition = "stored"
	case p.saved+p.covered+p.silent == s.Total:
		// Published text alone carries no audio disposition.
		s.AudioDisposition = ""
	default:
		s.AudioDisposition = "unproved"
	}
	s.Result.AudioDisposition = s.AudioDisposition
}
