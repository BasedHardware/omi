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

// serverLate is the builder's one day (quiet_server.AFTER in the Python backend).
const serverLate = 24 * time.Hour

// stampReleasedWords tells the v3 builder that the words this write adds come only from audio the
// server had long before, and when it had the last of it. The words are such words for as long as
// v3_released_words_landed_at equals v3_speech_landed_at: later words from a phone clear the
// release stamp even if the clock repeats.
func stampReleasedWords(fields, stored map[string]any, chunks []session.Chunk) {
	landed := value[time.Time](fields, speechLanded)
	if landed.IsZero() {
		return
	}
	accepted, released := newServerAudio(value[int64](stored, "sync_batch_session_revision"), landed, chunks)
	if !released {
		if stored[releasedLanded] != nil {
			fields[releasedLanded], fields[heldAccepted] = nil, nil
		}
		return
	}
	// The card holds the earlier words too, so fresh ones keep it an ordinary card.
	previous := value[time.Time](stored, speechLanded)
	if at := value[time.Time](stored, releasedLanded); !at.IsZero() && at.Equal(previous) {
		previous = value[time.Time](stored, heldAccepted)
	}
	if previous.After(accepted) {
		accepted = previous
	}
	fields[releasedLanded], fields[heldAccepted] = landed, accepted
}

// newServerAudio returns when the server had the newest audio behind the results that the published
// revision lacks, and whether it had all of it long enough for the words to count as released.
func newServerAudio(published int64, landed time.Time, chunks []session.Chunk) (time.Time, bool) {
	var newest time.Time
	for _, c := range chunks {
		if c.ResultRevision != 0 && c.ResultRevision <= published {
			continue
		}
		at, ok := serverHadAudio(c, landed)
		if !ok {
			return time.Time{}, false
		}
		if at.After(newest) {
			newest = at
		}
	}
	return newest, !newest.IsZero()
}

// serverHadAudio knows two kinds: a held file, which brings the time it was first accepted, and an
// upload that waited here, such as one parked until its owner pays.
func serverHadAudio(c session.Chunk, landed time.Time) (time.Time, bool) {
	var meta session.Metadata
	if json.Unmarshal(c.Metadata, &meta) == nil && meta.HoldContent != "" {
		if meta.HoldAcceptedAt == nil {
			return time.Time{}, false
		}
		return *meta.HoldAcceptedAt, true
	}
	kind, _ := c.Kind.Normalize()
	waited := !c.ReceivedAt.IsZero() && landed.Sub(c.ReceivedAt) > serverLate
	return c.ReceivedAt, kind == session.ExternalUpload && waited
}
