package batchconv

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	speechLanded   = "v3_speech_landed_at"
	releasedLanded = "v3_released_words_landed_at"
	heldAccepted   = "v3_held_audio_accepted_at"
)

// stampReleasedWords tells the v3 builder that the words this write adds come only from audio the
// server had accepted and held, and when it accepted the last of it. The words are such words for
// as long as v3_released_words_landed_at equals v3_speech_landed_at: later words from a phone move
// only the second. fields already carry the words and their v3 mark, so all of it commits together.
func stampReleasedWords(fields, stored map[string]any, chunks []session.Chunk) {
	landed := value[time.Time](fields, speechLanded)
	if landed.IsZero() {
		return
	}
	accepted, released := newHeldAudio(value[int64](stored, "sync_batch_session_revision"), chunks)
	if !released {
		return
	}
	if stored["v3_pending"] == true {
		// The builder has not taken the previous words yet and will read them together with these.
		previous := value[time.Time](stored, releasedLanded)
		if previous.IsZero() || !previous.Equal(value[time.Time](stored, speechLanded)) {
			return
		}
		if at := value[time.Time](stored, heldAccepted); at.After(accepted) {
			accepted = at
		}
	}
	fields[releasedLanded], fields[heldAccepted] = landed, accepted
}

// newHeldAudio returns when the server accepted the newest audio behind the results that the
// published revision lacks, and whether all of them come from held audio with a known time.
func newHeldAudio(published int64, chunks []session.Chunk) (time.Time, bool) {
	var newest time.Time
	for _, c := range chunks {
		if c.ResultRevision != 0 && c.ResultRevision <= published {
			continue
		}
		var meta session.Metadata
		if json.Unmarshal(c.Metadata, &meta) != nil || meta.HoldContent == "" || meta.HoldAcceptedAt == nil {
			return time.Time{}, false
		}
		if meta.HoldAcceptedAt.After(newest) {
			newest = *meta.HoldAcceptedAt
		}
	}
	return newest, !newest.IsZero()
}
