package speakerstore

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

// ScrubTranscript removes inactive voice references from one owner transcript.
func (s *Store) ScrubTranscript(tx *docstore.Tx, uid, cid string, owner fields) error {
	ref, err := docstore.Doc("users", uid, conversations, cid)
	if err != nil {
		return err
	}
	var doc fields
	if _, err = tx.Get(ref, &doc); err != nil {
		return err
	}
	raw, exists := doc["transcript_segments"]
	if !exists {
		return nil
	}
	var segments []any
	if transcriptparts.Is(raw) {
		segments, err = s.learningParts(tx, uid, cid, raw)
	} else {
		var data any
		data, err = s.Reveal(s.Codec, uid, raw, truthy(doc["transcript_segments_compressed"]))
		var ok bool
		segments, ok = data.([]any)
		if !ok {
			return speakers.ErrInvalidState
		}
	}
	if err != nil || segments == nil {
		return speakers.ErrInvalidState
	}
	changed, err := s.stripRevoked(tx, uid, owner, segments)
	if err != nil || !changed {
		return err
	}
	encoded, err := json.Marshal(segments)
	if err != nil {
		return err
	}
	protected, err := s.Codec.ProtectJSON(uid, encoded, doc["data_protection_level"] == "enhanced")
	if err != nil {
		return err
	}
	return s.StageConversation(tx, finalization.Ref{Owner: uid, ID: cid}, ref, fields{"transcript_segments": protected, "transcript_segments_compressed": true}, time.Time{})
}

func (s *Store) stripRevoked(tx *docstore.Tx, uid string, owner fields, segments []any) (bool, error) {
	var allowed map[string]bool
	changed := false
	for _, raw := range segments {
		segment := fieldMap(raw)
		if segment == nil {
			return false, speakers.ErrInvalidState
		}
		id, present := segment["recurring_voice_id"]
		if !present {
			continue
		}
		if allowed == nil {
			var e error
			allowed, e = s.activeRecurring(tx, uid, owner)
			if e != nil {
				return false, e
			}
		}
		voice, ok := id.(string)
		if !ok || !allowed[voice] {
			delete(segment, "recurring_voice_id")
			changed = true
		}
	}
	return changed, nil
}

func (s *Store) activeRecurring(tx *docstore.Tx, uid string, owner fields) (map[string]bool, error) {
	allowed := map[string]bool{}
	if !retainsVoices(owner) {
		return allowed, nil
	}
	index := fieldMap(owner[recurring])
	if len(index) > 25 || index == nil && truthy(owner[recurring]) {
		return nil, speakers.ErrInvalidState
	}
	for id, token := range index {
		profile, err := s.recurringProfile(tx, uid, "\x00", id, token, true)
		if err != nil {
			return nil, err
		}
		if profile.payload != nil && pooledVector(profile.payload, owner, s.Clock.Now(), true) != nil {
			allowed[id] = true
		}
	}
	return allowed, nil
}
