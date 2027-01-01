package usercontentstore

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func storedField[T any](raw any) T {
	if value, ok := raw.(T); ok {
		return value
	}
	return *new(T)
}

func exhausted(job record, now time.Time) bool {
	lease, _ := pyvalue.Timestamp(job["lease_until"])
	if job["state"] == "running" && lease.After(now) {
		return false
	}
	expiry, ok := pyvalue.Timestamp(job["expires_at"])
	attempts, _ := pyvalue.Integer(job["attempts"])
	return ok && !expiry.After(now) || attempts >= 5
}

func (s *Store) canTeach(ctx context.Context, tx docstore.TenantReadTx, owner, conversation, id string, job record) bool {
	var source record
	found, err := tx.Get([]string{"conversations", conversation}, &source)
	if err != nil || !found || pyvalue.Truthy(source["deleted"]) || pyvalue.Truthy(source["discarded"]) || pyvalue.Truthy(source["is_locked"]) {
		return false
	}
	remaining := 128
	if s.PrepareSpeech == nil || s.PrepareSpeech(ctx, tx, owner, conversation, source, &remaining, false) != nil {
		return false
	}
	return teachingAuthorized(source, job, id)
}

// speaker_profile_authority.person_teaching_authorized requires every
// contributing segment to retain both its original label and its authority.
func teachingAuthorized(source, job record, id string) bool {
	receipt := storedField[record](source["manual_speaker_assignments"])
	generation, ok := job["generation"].(int64)
	current, valid := receipt["generation"].(int64)
	_, hasGeneration := receipt["generation"]
	ids := storedField[[]any](job["segment_ids"])
	if !ok || hasGeneration && !valid || current < generation || len(ids) == 0 {
		return false
	}
	requireDecision := pyvalue.Truthy(receipt["segments"]) || pyvalue.Truthy(receipt["speakers"])
	allowed := map[string]bool{}
	segments := storedField[[]any](source["transcript_segments"])
	for _, raw := range segments {
		segment := storedField[record](raw)
		key := storedField[string](segment["id"])
		if key != "" && segment["person_id"] == id && !pyvalue.Truthy(segment["is_user"]) && (!requireDecision || permitsTeaching(receipt, segment, key, id)) {
			allowed[key] = true
		}
	}
	for _, raw := range ids {
		key := storedField[string](raw)
		if !allowed[key] {
			return false
		}
	}
	return true
}

// A scoped label cannot authorize a reused speaker number in another
// recording. A segment decision wins generation ties.
func permitsTeaching(receipt, segment record, key, id string) bool {
	segments := storedField[record](receipt["segments"])
	speakers := storedField[record](receipt["speakers"])
	choice := storedField[record](segments[key])
	speaker := storedField[record](speakers[fmt.Sprint(segment["speaker_id"])])
	scope := storedField[string](segment["speaker_id_scope"])
	if scopeID := speaker["speaker_id_scope"]; scopeID != nil && scopeID != scope && (speaker["source"] == "carried" || !strings.HasPrefix(scope, "conversation:")) {
		speaker = nil
	}
	direct := storedField[int64](choice["generation"])
	group := storedField[int64](speaker["generation"])
	if choice == nil || group > direct {
		choice = speaker
	}
	return choice["person_id"] == id && !pyvalue.Truthy(choice["is_user"]) && choice["use_for_speech_training"] != false
}
