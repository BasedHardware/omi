package storedcodec

import (
	"fmt"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// TestRecordedTaps replays every storedcodec tap the recorder took from Python
// (testdata/goldens/taps.json.gz). Where Python returns, the outcome is ok (or empty, Python's
// swallowed []) and the segments are Python's; where Python raises, the outcome is
// unavailable; where Python keeps a transcript that is not a list, it is unavailable too,
// because the response model rejects it.
func TestRecordedTaps(t *testing.T) {
	t.Parallel()
	c := crypt.New(readmodeltest.RecorderSecret)
	givens := map[string]readmodeltest.Given{}
	taps := readmodeltest.Load(t, "testdata/goldens")
	for i, tap := range taps {
		g, ok := givens[tap.Case]
		if !ok {
			g = readmodeltest.LoadGiven(t, tap.Case)
			givens[tap.Case] = g
		}
		oracle := tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:]
		t.Run(fmt.Sprintf("%03d-%s-%s", i, strings.TrimPrefix(tap.Case, "conversations-read-"), oracle), func(t *testing.T) {
			t.Parallel()
			in := readmodeltest.Input(t, tap)
			uid, isUID := in["uid"].(string)
			if !isUID {
				t.Fatalf("uid %#v", in["uid"])
			}
			loader := partsOf(g, uid)
			if strings.HasPrefix(tap.Error, "ListReadBudgetExhausted") {
				// load_parts found more parts than the page budget has left. The caller's loader
				// (capture.go parts) records the exhaustion beside the outcome and cuts the page.
				loader = exhaustedParts(t)
			}
			switch oracle {
			case "_reveal_json_value":
				replayReveal(t, c, tap, in, uid)
			case "decode_stored_transcript":
				got := Transcript(c, uid, map[string]any{"transcript_segments": in["raw_segments"]}, loader)
				replayTranscript(t, tap, got, in["raw_segments"] != nil, readmodeltest.Return(t, tap))
			case "_decrypt_conversation_data":
				data, isMap := in["conversation_data"].(map[string]any)
				if !isMap {
					t.Fatalf("conversation_data %T", in["conversation_data"])
				}
				got := Transcript(c, uid, data, loader)
				_, present := data["transcript_segments"]
				var want any
				if ret, ok := readmodeltest.Return(t, tap).(map[string]any); ok {
					want = ret["transcript_segments"]
				}
				replayTranscript(t, tap, got, present, want)
			default:
				t.Fatalf("no replay for oracle %s", tap.Oracle)
			}
		})
	}
	t.Logf("%d storedcodec taps replayed", len(taps))
}

func replayReveal(t *testing.T, c crypt.Codec, tap readmodeltest.Tap, in map[string]any, uid string) {
	t.Helper()
	compressed, isBool := in["compressed"].(bool)
	if !isBool {
		t.Fatalf("compressed %#v", in["compressed"])
	}
	got, err := RevealJSON(c, uid, in["raw"], compressed)
	if tap.Error != "" {
		if err == nil {
			t.Fatalf("Python raised %s; Go decoded %#v", tap.Error, got)
		}
		return
	}
	if err != nil {
		t.Fatalf("Python decoded the value; Go failed: %v", err)
	}
	readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
}

// replayTranscript checks one decode: present says the stored row had transcript_segments;
// want is Python's decoded transcript_segments (nil when it raised).
func replayTranscript(t *testing.T, tap readmodeltest.Tap, got readmodel.Transcript, present bool, want any) {
	t.Helper()
	switch list, isList := want.([]any); {
	case tap.Error != "":
		if got.Outcome != outcomeUnavailable {
			t.Fatalf("Python raised %s; Go answered %s %s", tap.Error, got.Form, got.Outcome)
		}
	case !present:
		if got.Form != formAbsent || got.Outcome != outcomeOK {
			t.Fatalf("no stored transcript; Go answered %s %s", got.Form, got.Outcome)
		}
	case isList:
		if got.Outcome != outcomeOK && got.Outcome != outcomeEmpty {
			t.Fatalf("Python decoded %d segments; Go answered %s %s", len(list), got.Form, got.Outcome)
		}
		readmodeltest.Equal(t, tap, got.Segments, list)
	default:
		if got.Outcome != outcomeUnavailable {
			t.Fatalf("Python kept a %T transcript the response model rejects; Go answered %s %s", want, got.Form, got.Outcome)
		}
	}
}

// exhaustedParts is a loader that refuses for the budget, and must be asked.
func exhaustedParts(t *testing.T) func(map[string]any) ([]any, error) {
	t.Helper()
	asked := false
	t.Cleanup(func() {
		if !asked {
			t.Error("Python's part loader ran out of budget; Go never loaded the parts")
		}
	})
	return func(map[string]any) ([]any, error) {
		asked = true
		return nil, readmodel.ErrBudgetExhausted
	}
}

// partsOf is transcript_multipart.load_parts over the case's seeded documents: each part's
// stored blob in manifest order, nil where the part document does not exist.
func partsOf(g readmodeltest.Given, uid string) func(map[string]any) ([]any, error) {
	return func(m map[string]any) ([]any, error) {
		cid, isCID := m["conversation_id"].(string)
		keys, isList := m["parts"].([]any)
		if !isCID || !isList {
			return nil, fmt.Errorf("manifest conversation_id %T parts %T", m["conversation_id"], m["parts"])
		}
		blobs := make([]any, len(keys))
		for i, key := range keys {
			name, isName := key.(string)
			if !isName {
				return nil, fmt.Errorf("part key %T", key)
			}
			if doc, ok := g.Documents["users/"+uid+"/conversations/"+cid+"/transcript_parts/"+name]; ok {
				blobs[i] = doc["blob"]
			}
		}
		return blobs, nil
	}
}
