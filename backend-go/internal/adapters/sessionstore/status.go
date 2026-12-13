package sessionstore

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// UploadStatus describes the current processing state of an upload.
type UploadStatus struct {
	JobID      string        `json:"job_id"`
	Status     string        `json:"status"`
	Files      int           `json:"total_files"`
	Total      int           `json:"total_segments"`
	Processed  int           `json:"processed_segments"`
	Successful int           `json:"successful_segments"`
	Failed     int           `json:"failed_segments"`
	Lane       string        `json:"lane"`
	PollAfter  int           `json:"poll_after_ms"`
	Reason     string        `json:"reason_code,omitempty"`
	Result     *UploadResult `json:"result,omitempty"`
}

// UploadResult lists the conversations and failure counts for a finished upload.
type UploadResult struct {
	SpeechDetectedNoText bool     `json:"speech_detected_no_text,omitempty"`
	New                  []string `json:"new_memories"`
	Updated              []string `json:"updated_memories"`
	Failed               int      `json:"failed_segments"`
	Total                int      `json:"total_segments"`
	Errors               []string `json:"errors"`
}

// Status reads the state of all chunks associated with an admitted upload.
func (s *Store) Status(ctx context.Context, a queue.Admitting, handle string) (UploadStatus, error) {
	if err := a.Err(); err != nil {
		return UploadStatus{}, err
	}
	status := UploadStatus{JobID: handle, Status: "queued", PollAfter: 3000}
	rows, err := s.pool.Query(ctx, `SELECT c.state,
		COALESCE(s.deleted_at IS NOT NULL,false),COALESCE(s.revision>s.flushed,false),
		c.result IS NOT NULL,COALESCE(c.metadata->'speech_detected_no_text'='true'::jsonb,false),COALESCE(s.conversation_id,''),
		COALESCE(NOT s.live AND s.session_id='bss_'||c.chunk_key,false),
		COALESCE((c.upload_details->($2::text)->>0)::integer,1), COALESCE(c.upload_details->($2::text)->>1,'fresh'),
		c.state='pending' AND c.route='gpu' AND t.entitlement_check_at IS NOT NULL
		  AND NOT COALESCE(c.metadata->>'funding'='byok',false)
		FROM session_chunks c JOIN queue_tenants t USING(uid) LEFT JOIN sessions s USING(uid,session_id)
		WHERE c.uid=$1 AND c.upload_ids @> ARRAY[$2::text]`, a.Tenant(), handle)
	if err != nil {
		return UploadStatus{}, err
	}
	defer rows.Close()
	result := &UploadResult{New: []string{}, Updated: []string{}, Errors: []string{}}
	parked := 0
	for rows.Next() {
		var state session.State
		var deleted, dirty, hasResult, noText, creates, held bool
		var cid string
		if err := rows.Scan(&state, &deleted, &dirty, &hasResult, &noText, &cid, &creates, &status.Files, &status.Lane, &held); err != nil {
			return UploadStatus{}, err
		}
		if noText && !deleted && state == session.Complete {
			result.SpeechDetectedNoText = true
		}
		if held && !deleted {
			parked++
		}
		status.addChunk(result, state, deleted, dirty, hasResult, cid, creates)
	}
	if err := rows.Err(); err != nil {
		return UploadStatus{}, err
	}
	if status.Total == 0 {
		return UploadStatus{}, session.ErrAbsent
	}
	if status.Processed == status.Total {
		status.Status = "completed"
		if status.Failed == status.Total {
			status.Status = "failed"
		} else if status.Failed > 0 {
			status.Status = "partial_failure"
		}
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
	if parked > 0 && parked+status.Successful == status.Total {
		status.Reason = "allowance_held"
		status.PollAfter = 300000
	}
	return status, nil
}

func (status *UploadStatus) addChunk(result *UploadResult, state session.State, deleted, dirty, hasResult bool, cid string, creates bool) {
	status.Total++
	switch {
	case deleted || state == session.Failed:
		status.Failed++
		status.Processed++
	case state == session.Silent || state == session.Complete && (!hasResult || !dirty && cid != ""):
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
