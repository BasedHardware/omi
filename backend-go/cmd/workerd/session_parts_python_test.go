package main

import (
	"encoding/base64"
	"encoding/json"
	"log/slog"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// pythonWire reads the storedcodec vector convention into Firestore values.
func pythonWire(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	var value any
	dec := json.NewDecoder(strings.NewReader(string(raw)))
	dec.UseNumber()
	if err := dec.Decode(&value); err != nil {
		t.Fatal(err)
	}
	var walk func(any) any
	walk = func(v any) any {
		switch x := v.(type) {
		case map[string]any:
			if encoded, ok := x["bytes_b64"].(string); ok && len(x) == 1 {
				blob, err := base64.StdEncoding.DecodeString(encoded)
				if err != nil {
					t.Fatal(err)
				}
				return blob
			}
			for k, item := range x {
				x[k] = walk(item)
			}
		case []any:
			for i, item := range x {
				x[i] = walk(item)
			}
		case json.Number:
			if n, err := x.Int64(); err == nil {
				return n
			}
			f, err := x.Float64()
			if err != nil {
				t.Fatal(err)
			}
			return f
		}
		return v
	}
	return walk(value)
}

// A conversation Python already stores in parts takes the session's words, with the switch
// on or off: Go reads Python's parts in the publishing transaction and keeps the unchanged ones.
func TestSessionWritesIntoAPythonMultipartConversation(t *testing.T) {
	for _, enabled := range []bool{true, false} {
		t.Run(map[bool]string{true: "on", false: "off"}[enabled], func(t *testing.T) { writeIntoPythonParts(t, enabled) })
	}
}

func writeIntoPythonParts(t *testing.T, enabled bool) {
	t.Helper()
	data, err := os.ReadFile("../../internal/adapters/conversationviews/readmodel/storedcodec/testdata/multipart_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Secret string `json:"secret"`
		Cases  []struct {
			Name     string          `json:"name"`
			Owner    string          `json:"owner"`
			Manifest json.RawMessage `json:"manifest"`
			Parts    json.RawMessage `json:"parts"`
			Python   json.RawMessage `json:"python_segments"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(data, &vectors); err != nil {
		t.Fatal(err)
	}
	tc := vectors.Cases[0]
	manifest := as[map[string]any](t, pythonWire(t, tc.Manifest))
	parts := as[[]any](t, pythonWire(t, tc.Parts))
	python := as[[]any](t, pythonWire(t, tc.Python))
	b := openPartsBench(t, enabled)
	b.writer.Codec = crypt.New(vectors.Secret)
	ctx := t.Context()
	owner, cid := tc.Owner, as[string](t, manifest["conversation_id"])
	var live []string
	for i, key := range as[[]any](t, manifest["parts"]) {
		live = append(live, as[string](t, key))
		if _, err := b.db.Raw.Doc("users/"+owner+"/conversations/"+cid+"/transcript_parts/"+live[i]).Set(ctx, map[string]any{"blob": parts[i]}); err != nil {
			t.Fatal(err)
		}
	}
	origin := time.Unix(int64(partsStart), 0).UTC()
	if _, err := b.db.Raw.Collection("users").Doc(owner).Set(ctx, map[string]any{"data_protection_level": "enhanced"}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.db.Raw.Doc("users/"+owner+"/conversations/"+cid).Set(ctx, map[string]any{
		"id": cid, "uid": owner, "sync_batch_session_id": "session", "status": "processing", "data_protection_level": "enhanced",
		"started_at": origin, "finished_at": origin.Add(200 * time.Second), "created_at": origin, "deleted": false,
		"transcript_segments": manifest, "transcript_segments_compressed": true, "has_content": true,
		transcriptparts.PresentField: true, transcriptparts.TrackedField: transcriptparts.Tracked(live),
	}); err != nil {
		t.Fatal(err)
	}
	row := session.Session{UID: owner, ID: "session", ConversationID: cid, CaptureStart: partsStart, Revision: 1, Kind: session.ExternalUpload}
	row.Metadata.ClientDeviceID, row.Metadata.Source = "ios_01234567", "omi"
	keys := sequence(3, 6) // 318 s onwards, after Python's 200 s
	if err := b.flush(t, &row, keys); err != nil {
		t.Fatalf("flush into Python parts: %v", err)
	}
	got := b.read(t, row)
	if len(got) <= len(python) {
		t.Fatalf("read %d segments, Python stored %d", len(got), len(python))
	}
	sameSegments(t, got[:len(python)], python)
	// Python's two full parts are unchanged, and for ASCII text Go's fingerprint is Python's,
	// so they stay as they are. The new words join the tail.
	stored := as[[]any](t, as[map[string]any](t, b.doc(t, row)["transcript_segments"])["parts"])
	if len(stored) != len(live) || stored[0] != live[0] || stored[1] != live[1] || len(b.children(t, row)) != len(live) {
		t.Fatalf("Python's unchanged parts were rewritten: %v", stored)
	}
}

// The switch is Python's multipart_transcript_write_enabled: on and a valid cohort, or nobody.
// A cohort can hold user IDs, so the startup line gives only their number.
func TestPartsSwitchAdmitsNobodyWithoutAValidCohort(t *testing.T) {
	t.Parallel()
	const missing = "\x00"
	for name, c := range map[string]struct {
		writes, cohort string
		admitted       []string
		logged         string
	}{
		"off":                     {"off", "all", nil, "on=false cohort_valid=false everyone=false percent=0 named_users=0"},
		"switch missing":          {missing, "all", nil, "on=false cohort_valid=false everyone=false percent=0 named_users=0"},
		"list missing":            {"on", missing, nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"list empty":              {"on", "", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"list blank":              {"on", " \n", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"only a comma":            {"on", ",", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"empty user":              {"on", "uid:", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"trailing comma":          {"on", "uid:owner-a,", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"no prefix":               {"on", "owner-a,owner-b", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"one bad entry":           {"on", "uid:owner-a,junk", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"all with another entry":  {"on", "all,uid:owner-a", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"percent out of range":    {"on", "pct:101", nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"JSON instead of a list":  {"on", `["owner-a"]`, nil, "on=true cohort_valid=false everyone=false percent=0 named_users=0"},
		"two users, one repeated": {"on", "uid:owner-a,uid:owner-b,uid:owner-a", []string{"owner-a", "owner-b"}, "on=true cohort_valid=true everyone=false percent=0 named_users=2"},
		"everyone":                {"on", "all", []string{"owner-a", "owner-b", "owner-c"}, "on=true cohort_valid=true everyone=true percent=0 named_users=0"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			parts := readParts(func(key string) (string, bool) {
				v := map[string]string{"CONVERSATIONS_V3_MULTIPART_WRITES": c.writes, "CONVERSATIONS_V3_MULTIPART_WRITE_COHORT": c.cohort}[key]
				if v == missing {
					return "", false
				}
				return v, true
			})
			for _, uid := range []string{"owner-a", "owner-b", "owner-c", ""} {
				if parts.admits(uid) != slices.Contains(c.admitted, uid) {
					t.Errorf("admits(%q) = %t", uid, parts.admits(uid))
				}
			}
			var out strings.Builder
			parts.log(slog.New(slog.NewTextHandler(&out, nil)))
			if !strings.HasSuffix(out.String(), "msg=go_batch_transcript_parts "+c.logged+"\n") || strings.Contains(out.String(), "owner") {
				t.Errorf("logged %s", out.String())
			}
		})
	}
}
