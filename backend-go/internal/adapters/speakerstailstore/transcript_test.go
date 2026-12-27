package speakerstailstore

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func TestEncodedRecordingMembers(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.store.Codec = crypt.New(strings.Repeat("t", 32))
	inline, err := b.store.Codec.Seal(b.uid, []byte(`[{"id":"i","text":"first","speaker_id":3,"speaker_id_scope":"run","start":0.5,"end":1}]`))
	if err != nil {
		t.Fatal(err)
	}
	root := "users/" + b.uid + "/conversations/"
	b.put(t, root+"c", row{"data_protection_level": "enhanced", "transcript_segments": inline, "v3_derived": true})
	b.request(t, 7, "", "", 200, `"text":"first"`)
	b.request(t, 7, "", "", 200, `"speaker_id":3`)
	lines := make([]any, 97)
	for i := range lines {
		lines[i] = row{"text": "part", "start": i, "end": i + 1, "speaker_id": 2}
	}
	lines[96] = row{"text": "last", "start": 96, "end": 97}
	write, err := transcriptparts.Prepare(b.store.Codec, b.uid, "d", lines, nil, b.store.Clock.Now())
	if err != nil {
		t.Fatal(err)
	}
	b.put(t, root+"c", row{"data_protection_level": "enhanced", "transcript_segments": inline, "recording_speaker_scopes": []string{"run"}})
	b.put(t, root+"d", row{"data_protection_level": "enhanced", "transcript_segments": write.Manifest, "recording_speaker_scopes": []string{"run"}})
	b.request(t, 7, "", "", 503, "Transcript unavailable")
	for key, blob := range write.Blobs {
		b.put(t, root+"d/transcript_parts/"+key, row{"blob": blob})
	}
	b.request(t, 7, "", "", 200, `"text":"last"`)
	b.request(t, 7, "", "", 200, `"text":"part"`)
	b.put(t, root+"c", row{"transcript_segments": write.Manifest, "v3_derived": true})
	b.request(t, 7, "", "", 503, "Transcript unavailable")
}

func TestRecordingMarker(t *testing.T) {
	b := open(t)
	b.seed(t)
	root := "users/" + b.uid
	b.request(t, 7, "", "", 200, "hello")
	b.put(t, root+"/conversations/c", row{"id": "bad/id"})
	out := b.request(t, 7, "", "", 503, "Transcript unavailable")
	if out.Header["Retry-After"] == "" {
		t.Fatal("missing retry delay")
	}
	b.seed(t)
	b.put(t, root+"/deleted_conversations/c", row{})
	b.request(t, 7, "", "", 404, "")
}

func TestSpeakerMarkerFailure(t *testing.T) {
	for _, tc := range []struct {
		name        string
		route       int
		body, query string
	}{
		{"clip", 4, "", clipQuery},
		{"prompts", 2, "", "owner_excerpt=true"},
		{"reject", 0, rejectBody, ""},
		{"answer", 3, answerBody, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := open(t)
			b.seed(t)
			b.put(t, "users/"+b.uid+"/conversations/c", row{
				"id": "bad/id", "created_at": b.store.Clock.Now(),
				"transcript_segments": []row{{"id": "s", "speaker_id": 2, "text": "hello"}},
			})
			out := b.request(t, tc.route, tc.body, tc.query, 503, "Transcript unavailable")
			if out.Header["Retry-After"] != "2" {
				t.Fatalf("retry delay %q", out.Header["Retry-After"])
			}
		})
	}
}
