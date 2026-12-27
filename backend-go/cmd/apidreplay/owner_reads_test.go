package apidreplay

import (
	"crypto/sha256"
	"encoding/hex"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestOwnerRecaps(t *testing.T) {
	replay(t, unpackCases(t, "owner-recaps"), ownerReads)
}

func TestOwnerPeople(t *testing.T) {
	replay(t, unpackCases(t, "owner-people"), ownerReads)
}

func ownerReads(t *testing.T, e env) apix.Unit {
	t.Helper()
	// The recorder consumes four seeded UUIDs before current_generation.
	gen := sha256.Sum256([]byte("parity-id:" + strconv.Itoa(e.IDSeed) + ":5"))
	gen[6] = gen[6]&0x0f | 0x40
	gen[8] = gen[8]&0x3f | 0x80
	s := usercontentstore.New(e.Docs, e.Redis, e.Clock, func() string { return hex.EncodeToString(gen[:16]) })
	s.PersonView = speakerstore.ReadPerson
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	s.StatsTranscript = func(owner string, row map[string]any) []any {
		return storedcodec.Transcript(codec, owner, row, nil).Segments
	}
	bucket, configured := e.Variables["BUCKET_SPEECH_PROFILES"]
	if !configured {
		bucket = "speech-profiles"
	}
	if bucket != "" {
		s.SampleURLs = speakerstore.NewProfile(speechObjects(t, e.Objects, bucket), e.Redis).SampleURLs
	}
	return usercontent.Unit(usercontent.Ports{Ratings: s, Usage: s, Recaps: s, Profiles: s, People: s}, e.Clock)
}

// Retain the unmodified Python recording. Only the three approved fields
// on a recap itself are absent from the owner response.
func omitRecapFields(body any) {
	row, ok := body.(map[string]any)
	if !ok {
		return
	}
	if summaries, ok := row["summaries"].([]any); ok {
		for _, summary := range summaries {
			omitRecapFields(summary)
		}
		return
	}
	delete(row, "carry_conversation_ids")
	delete(row, "notification_delivery_completed")
	delete(row, "hidden")
}
