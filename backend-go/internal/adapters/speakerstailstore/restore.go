package speakerstailstore

import (
	"math"
	"strconv"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

const assignments = "manual_speaker_assignments"

func (s *Store) readReceipt(uid string, m row) (row, error) {
	if m[assignments] == nil {
		return row{}, nil
	}
	decoded, err := s.Reveal(s.Codec, uid, m[assignments], pyvalue.Truthy(m[assignments+"_compressed"]))
	if err != nil {
		return nil, api.ErrReceipt
	}
	return object(decoded), nil
}

func (s *Store) restoreReceipt(tx *docstore.Tx, uid string, r api.Speaker, limit any) error {
	ref, m, err := get(tx, uid, "conversations", r.ConversationID)
	if err != nil {
		return err
	}
	receipt, err := s.readReceipt(uid, m)
	if err != nil {
		return err
	}
	if _, valid := receipt["speakers"].(row); !valid && pyvalue.Truthy(receipt["speakers"]) {
		return api.ErrReceipt
	}
	if limit == nil {
		return nil
	}
	changed, err := removeExclusions(receipt, r, limit)
	if err != nil {
		return err
	}
	if !changed {
		return nil
	}
	if value, present := receipt["generation"]; present {
		switch n := value.(type) {
		case int64:
			if n == math.MaxInt64 {
				return api.ErrReceipt
			}
			receipt["generation"] = n + 1
		case bool:
			receipt["generation"] = 1
			if n {
				receipt["generation"] = 2
			}
		case float64:
			receipt["generation"] = n + 1
		default:
			return api.ErrReceipt
		}
	} else {
		receipt["generation"] = 1
	}
	data, err := transcriptparts.EncodeJSON(receipt)
	if err != nil {
		return api.ErrReceipt
	}
	protected, err := s.Codec.ProtectJSON(uid, data, m["data_protection_level"] == "enhanced")
	if err != nil {
		return err
	}
	patch := row{assignments: protected, assignments + "_compressed": true}
	return s.StageConversation(tx, finalization.Ref{Owner: uid, ID: r.ConversationID}, ref, patch, time.Time{})
}

func generationNumber(v any) (int64, bool) {
	switch n := v.(type) {
	case int64:
		return n, true
	case bool:
		if n {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func restorable(entry row, limit any) (bool, error) {
	rejection := object(entry["rejection"])
	if len(rejection) == 0 && pyvalue.Truthy(entry["rejection"]) {
		return false, api.ErrReceipt
	}
	gen, ok := generationNumber(entry["generation"])
	if !ok {
		return false, nil
	}
	maxGen, valid := generationNumber(limit)
	if !valid {
		if n, ok := limit.(float64); ok {
			return float64(gen) <= n && exclusion(entry, rejection), nil
		}
		return false, api.ErrReceipt
	}
	return gen <= maxGen && exclusion(entry, rejection), nil
}

func exclusion(entry, rejection row) bool {
	kind, known := rejection["kind"]
	return (!known || kind == "not_a_person") && !pyvalue.Truthy(entry["is_user"]) && !pyvalue.Truthy(entry["person_id"])
}

func removeExclusions(receipt row, r api.Speaker, generation any) (bool, error) {
	speakers := object(receipt["speakers"])
	key := strconv.Itoa(r.SpeakerID)
	changed, err := restorable(object(speakers[key]), generation)
	if err != nil {
		return false, err
	}
	if changed {
		delete(speakers, key)
	}
	segments := object(receipt["segments"])
	if len(segments) == 0 && pyvalue.Truthy(receipt["segments"]) {
		return false, api.ErrReceipt
	}
	original := len(segments)
	for id, item := range segments {
		entry := object(item)
		if entry["speaker_id"] != int64(r.SpeakerID) {
			continue
		}
		drop, entryErr := restorable(entry, generation)
		if entryErr != nil {
			return false, entryErr
		}
		if drop {
			delete(segments, id)
		}
	}
	if original > 0 && len(segments) == 0 {
		delete(receipt, "segments")
	}
	return changed || original != len(segments), nil
}
