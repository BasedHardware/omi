package speakerstailstore

import (
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

// members reads the recording as a rename does. The recording picker has its own reader, which
// cmd/apid/speakerpicker binds and the replays cover.
func (b bench) members(t *testing.T) (recording, error) {
	t.Helper()
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: b.uid}, Unit: "speakerstail", Method: "POST", Pattern: "/"})
	return b.store.members(t.Context(), call, "c")
}

func (b bench) lines(t *testing.T, want int, contains string) {
	t.Helper()
	rec, err := b.members(t)
	refused, failed := errors.AsType[*apix.Error](err)
	if failed != (want != 200) || (err != nil && !failed) || (failed && refused.Status != want) {
		t.Fatalf("recording lines: %v, want %d", err, want)
	}
	text := ""
	for _, m := range rec.rows {
		raw, e := json.Marshal(segments(m))
		if e != nil {
			t.Fatal(e)
		}
		text += string(raw)
	}
	if failed {
		text = fmt.Sprint(refused.Detail)
	}
	if !strings.Contains(text, contains) {
		t.Fatalf("recording lines %q lack %q", text, contains)
	}
}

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
	b.lines(t, 200, `"text":"first"`)
	b.lines(t, 200, `"speaker_id":3`)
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
	b.lines(t, 503, "Transcript unavailable")
	for key, blob := range write.Blobs {
		b.put(t, root+"d/transcript_parts/"+key, row{"blob": blob})
	}
	b.lines(t, 200, `"text":"last"`)
	b.lines(t, 200, `"text":"part"`)
	b.put(t, root+"c", row{"transcript_segments": write.Manifest, "v3_derived": true})
	b.lines(t, 503, "Transcript unavailable")
}

func TestRecordingMarker(t *testing.T) {
	b := open(t)
	b.seed(t)
	root := "users/" + b.uid
	b.lines(t, 200, "hello")
	b.put(t, root+"/conversations/c", row{"id": "bad/id"})
	_, err := b.members(t)
	if out, ok := errors.AsType[*apix.Error](err); !ok || out.Status != 503 || out.Header["Retry-After"] != "2" {
		t.Fatalf("an unreadable marker answered %v", err)
	}
	b.seed(t)
	b.put(t, root+"/deleted_conversations/c", row{})
	if _, err := b.members(t); !errors.Is(err, api.ErrMissing) {
		t.Fatalf("a deleted recording read as %v", err)
	}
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
