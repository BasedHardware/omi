package speakerstore

import (
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func (s *Store) teachingAllowed(tx *docstore.Tx, uid, cid string, w *learningState, job fields) (bool, error) {
	source := w.source
	var receipt fields
	if raw := source["manual_speaker_assignments"]; raw != nil {
		decoded, err := s.Reveal(s.Codec, uid, raw, truthy(source["manual_speaker_assignments_compressed"]))
		if err != nil {
			return false, speakers.ErrInvalidState
		}
		receipt = fieldMap(decoded)
	}
	generation, ok := job["generation"].(int64)
	current, valid := receipt["generation"].(int64)
	if !ok || !valid && receipt["generation"] != nil || generation > current {
		return false, nil
	}
	ids := field[[]any](job, "segment_ids")
	if len(ids) == 0 {
		return job["target"] != "person" && current == generation, nil
	}
	if w.segments == nil {
		segments, err := s.teachingSegments(tx, uid, cid, source)
		if err != nil {
			return false, err
		}
		w.segments = segments
	}
	return allContributors(w.segments, receipt, job, ids), nil
}

func (s *Store) teachingSegments(tx *docstore.Tx, uid, cid string, source fields) ([]any, error) {
	raw := source["transcript_segments"]
	if transcriptparts.Is(raw) {
		return s.learningParts(tx, uid, cid, raw)
	}
	if fieldMap(raw) != nil {
		return nil, speakers.ErrInvalidState
	}
	return s.inlineTeachingSegments(uid, raw, truthy(source["transcript_segments_compressed"])), nil
}

func (s *Store) inlineTeachingSegments(uid string, raw any, compressed bool) []any {
	decoded, err := s.Reveal(s.Codec, uid, raw, compressed)
	segments, ok := decoded.([]any)
	// An invalid transcript cannot authorize a teaching attempt.
	if err != nil || !ok {
		return []any{}
	}
	return segments
}

func (s *Store) learningParts(tx *docstore.Tx, uid, cid string, raw any) ([]any, error) {
	manifest, err := transcriptparts.Parse(cid, raw)
	if err != nil {
		return nil, speakers.ErrInvalidState
	}
	blobs := make(map[string][]byte)
	for _, part := range manifest.Parts() {
		ref, refErr := docstore.Doc("users", uid, conversations, cid, transcriptparts.Collection, part)
		if refErr != nil {
			return nil, refErr
		}
		var row fields
		if _, readErr := tx.Get(ref, &row); readErr != nil {
			return nil, readErr
		}
		blobs[part] = field[[]byte](row, "blob")
	}
	segments, err := manifest.Decode(s.Codec, uid, blobs)
	if err != nil {
		return nil, speakers.ErrInvalidState
	}
	return segments, nil
}

func allContributors(segments []any, receipt, job fields, ids []any) bool {
	allowed := map[string]bool{}
	for _, item := range segments {
		seg := fieldMap(item)
		if authorizedLabel(seg, receipt, job) {
			allowed[field[string](seg, "id")] = true
		}
	}
	for _, item := range ids {
		id, ok := item.(string)
		if !ok || !allowed[id] {
			return false
		}
	}
	return true
}

func authorizedLabel(seg, receipt, job fields) bool {
	decision := teachingDecision(seg, receipt)
	train := decision["use_for_speech_training"] != false
	if job["target"] == "person" {
		id := field[string](job, "person_id")
		if id == "" || seg["person_id"] != id || truthy(seg["is_user"]) {
			return false
		}
		if !truthy(receipt["segments"]) && !truthy(receipt["speakers"]) {
			return true
		}
		return decision["person_id"] == id && !truthy(decision["is_user"]) && train
	}
	if !truthy(seg["is_user"]) || truthy(seg["person_id"]) || !truthy(decision["is_user"]) || truthy(decision["person_id"]) || truthy(decision["rejection"]) {
		return false
	}
	card, ok := job["card_generation"].(int64)
	return train || ok && decision["generation"] == card && !truthy(decision["segment_only"])
}

func teachingDecision(seg, receipt fields) fields {
	exact := field[fields](field[fields](receipt, "segments"), field[string](seg, "id"))
	speaker := field[string](seg, "speaker_id")
	if n, ok := seg["speaker_id"].(int64); ok {
		speaker = strconv.FormatInt(n, 10)
	}
	group := field[fields](field[fields](receipt, "speakers"), speaker)
	scope := field[string](seg, "speaker_id_scope")
	if group["speaker_id_scope"] != nil && group["speaker_id_scope"] != scope && (group["source"] == "carried" || !strings.HasPrefix(scope, "conversation:")) {
		return exact
	}
	if exact == nil || number(group["generation"]) > number(exact["generation"]) {
		return group
	}
	return exact
}

func (s *Store) alreadyStored(uid string, person, user, job fields, now time.Time) bool {
	if job["target"] == "person" {
		if s.enrolled(uid, person, job, now) {
			return true
		}
		source := field[fields](person, "speech_sample_source")
		return voiceReadiness(person) == "ready" && matchesEvidence(job, source, "stored_at")
	}
	if !usableVector(field[[]any](user, "speaker_embedding")) {
		return false
	}
	for _, raw := range field[[]any](user, "owner_voice_confirmations") {
		if matchesEvidence(job, fieldMap(raw), "at") {
			return true
		}
	}
	return false
}

func usableVector(vector []any) bool {
	var nonzero bool
	for _, component := range vector {
		switch component.(type) {
		case int64, float64:
			v := number(component)
			if math.IsInf(v, 0) || math.IsNaN(v) {
				return false
			}
			nonzero = nonzero || v != 0
		default:
			return false
		}
	}
	return nonzero
}

func matchesEvidence(job, source fields, key string) bool {
	created, stored := timestamp(job["created_at"]), timestamp(source[key])
	if created.IsZero() || stored.Before(created) || !matchesSegments(job, source) {
		return false
	}
	if key == "at" && job["card_generation"] != nil {
		return source["generation"] == job["card_generation"]
	}
	return coversGeneration(job, source)
}

func coversGeneration(job, source fields) bool {
	n, valid := source["generation"].(int64)
	required, ok := job["generation"].(int64)
	return valid && ok && n >= required
}

func matchesSegments(job, source fields) bool {
	ids := field[[]any](source, "segment_ids")
	if len(ids) == 0 || source["conversation_id"] != field[string](job, "conversation_id") {
		return false
	}
	for _, raw := range ids {
		id, ok := raw.(string)
		if !ok || !slices.Contains(field[[]any](job, "segment_ids"), any(id)) {
			return false
		}
	}
	return true
}

func (s *Store) enrolled(uid string, person, job fields, now time.Time) bool {
	blob := field[string](person, "speaker_auto_enroll_pool")
	if blob == "" || len(blob) > 128*1024 || s.DisableAutoEnroll {
		return false
	}
	aad := voiceAAD("speaker-auto-enroll", uid, field[string](job, "person_id"))
	raw, err := s.Codec.OpenAAD(uid, blob, aad)
	if err != nil {
		return false
	}
	var pool struct {
		Version int      `json:"v"`
		Model   string   `json:"model"`
		Entries []fields `json:"entries"`
	}
	if json.Unmarshal(raw, &pool) != nil || pool.Version != 1 || pool.Model != "wespeaker-voxceleb-resnet34-LM:v2" || len(pool.Entries) > 5 {
		return false
	}
	for _, entry := range pool.Entries {
		if gen, ok := entry["generation"].(float64); ok && gen == math.Trunc(gen) {
			entry["generation"] = int64(gen)
		}
		age := float64(now.UnixMicro())/1e6 - number(entry["at"])
		if age >= 0 && age <= 90*86400 && activeVector(entry) && matchesSegments(job, entry) && coversGeneration(job, entry) {
			return true
		}
	}
	return false
}

func activeVector(entry fields) bool {
	vector := field[[]any](entry, "vector")
	if len(vector) != 256 {
		return false
	}
	var norm float64
	for _, v := range vector {
		x, ok := v.(float64)
		if !ok {
			return false
		}
		norm += x * x
	}
	return norm >= 1e-16
}
