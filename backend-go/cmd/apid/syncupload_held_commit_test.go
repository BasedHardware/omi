package main

import (
	"encoding/base64"
	"encoding/json"

	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

var heldSummaryKey = "cache:" + base64.StdEncoding.EncodeToString([]byte("batch_held_audio_summary:uid-test-sync"))

func TestHeldCommit(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "dev")
	replayPollCases(t, "testdata/statuspoll/commits.json")
}

func (tc storedPoll) checkCommit(t *testing.T, db docstoretest.Bench) {
	t.Helper()
	for path, v := range tc.Changed {
		tc.Docs[path] = pollValue[map[string]any](pollNumbers(t, v))
	}
	for _, col := range []string{"users/uid-test-sync/conversations", "users/uid-test-sync/episode_links", "batch_pipeline_dev_jobs", "batch_pipeline_dev_allowance_holds"} {
		docs, err := db.Raw.Collection(col).Documents(t.Context()).GetAll()
		if err != nil {
			t.Fatal(err)
		}
		for _, doc := range docs {
			if tc.Docs[col+"/"+doc.Ref.ID] == nil {
				t.Errorf("unexpected %s/%s", col, doc.Ref.ID)
			}
		}
	}
	for path, want := range tc.Docs {
		snap, err := db.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		got := snap.Data()
		if _, changed := tc.Changed[path]; changed {
			normalizeCommit(t, got)
			normalizeCommit(t, want)
		}
		for k, v := range want {
			if g, ok := got[k]; !ok || !samePollJSON(t, typedCommitValue(g), typedCommitValue(v)) {
				t.Errorf("%s %s got %#v want %#v", path, k, g, v)
			}
			delete(got, k)
		}
		if len(got) > 0 {
			t.Errorf("extra %s: %v", path, got)
		}
	}
}

func normalizeCommit(t *testing.T, row map[string]any) {
	t.Helper()
	const uid = "uid-test-sync"
	codec := crypt.New(strings.Repeat("a", 32))
	if v, ok := row["home_list_transcript_source_version"]; ok && v != row["home_source_version"] {
		t.Fatal("Home source mismatch")
	}
	for _, key := range []string{"home_source_version", "home_list_transcript_source_version", "home_display_version", "memo_token", "generation"} {
		if s, ok := row[key].(string); ok {
			id, err := uuid.Parse(s)
			if err != nil || id.Version() != 4 || len(s) != 32 {
				t.Fatalf("bad %s %s", key, s)
			}
			row[key] = "uuid4"
		}
	}
	for _, key := range []string{"home_display", "home_list_transcript"} {
		if s, ok := row[key].(string); ok {
			raw, err := codec.Open(uid, s)
			var content map[string]any
			if err != nil || json.Unmarshal(raw, &content) != nil {
				t.Fatalf("%s: %v", key, err)
			}
			row[key] = content
		}
	}
	for _, key := range []string{"transcript_segments", "user_corrections"} {
		v, exists := row[key]
		if !exists {
			continue
		}
		if wrapped, ok := v.(map[string]any); ok {
			b, err := base64.StdEncoding.DecodeString(pollValue[string](wrapped["$bytes"]))
			if err != nil {
				t.Fatal(err)
			}
			v = b
		}
		_, sealed := v.(string)
		if sealed != (row["data_protection_level"] == "enhanced") {
			t.Fatal("storage format")
		}
		d := storedcodec.Transcript(codec, uid, map[string]any{"data_protection_level": row["data_protection_level"], "transcript_segments": v, "transcript_segments_compressed": row[key+"_compressed"]}, nil)
		if d.Outcome != "ok" {
			t.Fatalf("decode %s %v", key, d.Outcome)
		}
		row[key] = d.Segments
	}
}

func typedCommitValue(value any) any {
	switch v := value.(type) {
	case float64:
		return apix.Float(v)
	case map[string]any:
		for k, item := range v {
			v[k] = typedCommitValue(item)
		}
	case []any:
		for i, item := range v {
			v[i] = typedCommitValue(item)
		}
	}
	return value
}
