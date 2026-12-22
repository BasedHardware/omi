package rowprep

import (
	"errors"
	"fmt"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	oraclePrepare   = "database.conversations:prepare_conversation_for_read"
	oracleMultipart = "database.transcript_pointer:decode_stored_transcript"
	oracleZone      = "database.notifications:get_cached_user_time_zone"
	oracleVoices    = "database.recurring_voices:suggestable_ids"
	oracleOverlay   = "utils.agent_capabilities.transcripts:load_entries"
)

// TestRecordedTaps replays every prepare_conversation_for_read tap the recorder took from
// Python (testdata/goldens/taps.json.gz). The inputs Prepare takes from other components are
// Python's own recorded answers: a multipart transcript is the storedcodec tap of the same
// case and conversation, and the owner facts are the case's rowfacts taps. The other stored
// forms are decoded as prepare_conversation_for_read does, by the pythonReveal stand-in.
// Where Python returns None, Go answers false; where Python raises, Go answers an error. The
// rows in readmodeltest.Refusals are the one exception: storedcodec refuses their transcript,
// and Prepare must pass that refusal on as readmodel.ErrUnprovable.
func TestRecordedTaps(t *testing.T) {
	t.Parallel()
	c := crypt.New(readmodeltest.RecorderSecret)
	multipart := map[string]readmodeltest.Tap{}
	for _, tap := range readmodeltest.Load(t, "../storedcodec/testdata/goldens", oracleMultipart) {
		raw := asMap(readmodeltest.Input(t, tap)["raw_segments"])
		multipart[tap.Case+"/"+asString(raw["conversation_id"])] = tap
	}
	facts := map[string][]readmodeltest.Tap{}
	for _, tap := range readmodeltest.Load(t, "../rowfacts/testdata/goldens", oracleZone, oracleVoices, oracleOverlay) {
		facts[tap.Case] = append(facts[tap.Case], tap)
	}
	givens := map[string]readmodeltest.Given{}
	taps := readmodeltest.Load(t, "testdata/goldens", oraclePrepare)
	refusals := readmodeltest.Refusals()
	reached := map[string]bool{}
	for i, tap := range taps {
		key := tap.Case + "/" + asString(asMap(readmodeltest.Input(t, tap)["conversation_data"])["id"])
		refused, isRefused := refusals[key]
		if isRefused {
			reached[key] = true
		}
		g, ok := givens[tap.Case]
		if !ok {
			g = readmodeltest.LoadGiven(t, tap.Case)
			givens[tap.Case] = g
		}
		t.Run(fmt.Sprintf("%03d-%s", i, strings.TrimPrefix(tap.Case, "conversations-read-")), func(t *testing.T) {
			t.Parallel()
			in := readmodeltest.Input(t, tap)
			uid := asString(in["uid"])
			fields := asMap(in["conversation_data"]) // nil for Python's None
			stored := readmodel.Stored{ID: asString(fields["id"]), Fields: fields}
			transcript := recordedTranscript(t, c, uid, fields, multipart[tap.Case+"/"+asString(fields["id"])])
			if isRefused {
				transcript = readmodel.Transcript{Form: "multipart", Outcome: "unprovable"} // storedcodec's required answer
			}
			row, present, err := Prepare(stored, transcript, uid, c, pythonReveal(c, uid),
				recordedFacts(t, facts[tap.Case]), g.Clock)
			want := readmodeltest.Return(t, tap)
			switch {
			case isRefused:
				if _, isMultipart := fields["transcript_segments"].(map[string]any); tap.Error != "" || want == nil || !isMultipart {
					t.Fatalf("listed refusal (%s), but Python no longer serves this multipart row: drop the entry", refused)
				}
				if !errors.Is(err, readmodel.ErrUnprovable) || present {
					t.Fatalf("listed refusal (%s): Go answered present=%v err=%v, want ErrUnprovable", refused, present, err)
				}
			case errors.Is(err, readmodel.ErrUnprovable):
				t.Fatalf("Go refused as unprovable a row not in readmodeltest.Refusals: %v", err)
			case tap.Error != "":
				if err == nil {
					t.Fatalf("Python raised %s; Go answered present=%v", tap.Error, present)
				}
			case err != nil:
				t.Fatalf("Python answered; Go failed: %v", err)
			case want == nil:
				if present {
					t.Fatal("Python read the row as None; Go served it")
				}
			case !present:
				t.Fatal("Python served the row; Go read it as None")
			default:
				readmodeltest.Equal(t, tap, map[string]any(row), want)
			}
		})
	}
	for key := range refusals {
		if !reached[key] {
			t.Errorf("refusal %s matches no tap: drop it", key)
		}
	}
	t.Logf("%d rowprep taps replayed, %d refusals", len(taps), len(refusals))
}

// recordedTranscript is the transcript storedcodec hands Prepare for this stored row. A
// multipart transcript is Python's recorded decode (mp); the recording keeps no part_ends.
func recordedTranscript(t *testing.T, c crypt.Codec, uid string, fields map[string]any, mp readmodeltest.Tap) readmodel.Transcript {
	t.Helper()
	raw, present := fields["transcript_segments"]
	compressed := truthy(fields["transcript_segments_compressed"])
	enhanced := fields["data_protection_level"] == "enhanced"
	switch v := raw.(type) {
	case nil:
		if !present {
			return readmodel.Transcript{Form: "absent", Outcome: "ok"}
		}
	case []any:
		return readmodel.Transcript{Form: "inline", Outcome: "ok", Segments: v}
	case map[string]any:
		if mp.Oracle == "" {
			t.Fatalf("no recorded multipart decode for %v", fields["id"])
		}
		if mp.Error != "" {
			return readmodel.Transcript{Form: "multipart", Outcome: "unavailable"}
		}
		return readmodel.Transcript{Form: "multipart", Outcome: "ok", Segments: asList(readmodeltest.Return(t, mp))}
	case []byte:
		if !compressed {
			return readmodel.Transcript{Form: "compressed", Outcome: "unavailable"}
		}
		parsed, err := inflateJSON(v)
		list, isList := parsed.([]any)
		switch {
		case enhanced && err != nil:
			return readmodel.Transcript{Form: "compressed", Outcome: "empty", Segments: []any{}}
		case err != nil || !isList || (!enhanced && !allMaps(list)):
			if enhanced {
				return readmodel.Transcript{Form: "compressed", Outcome: "unavailable"}
			}
			return readmodel.Transcript{Form: "compressed", Outcome: "dropped"}
		}
		return readmodel.Transcript{Form: "compressed", Outcome: "ok", Segments: list}
	case string:
		if enhanced {
			parsed, err := pythonReveal(c, uid)(v, compressed)
			if err != nil {
				return readmodel.Transcript{Form: "encrypted", Outcome: "empty", Segments: []any{}}
			}
			if list, isList := parsed.([]any); isList {
				return readmodel.Transcript{Form: "encrypted", Outcome: "ok", Segments: list}
			}
		}
		return readmodel.Transcript{Form: "encrypted", Outcome: "unavailable"}
	}
	return readmodel.Transcript{Form: "inline", Outcome: "unavailable"}
}

func allMaps(list []any) bool {
	for _, item := range list {
		if _, ok := item.(map[string]any); !ok {
			return false
		}
	}
	return true
}

var errRecorded = errors.New("recorded oracle raised")

// recordedFacts answers each owner read with Python's recorded answer in the same case. A read
// Python did not make in that case fails the test.
func recordedFacts(t *testing.T, taps []readmodeltest.Tap) readmodel.OwnerFacts {
	t.Helper()
	find := func(oracle string, match func(map[string]any) bool) (any, error) {
		for _, tap := range taps {
			if tap.Oracle == oracle && match(readmodeltest.Input(t, tap)) {
				if tap.Error != "" {
					return nil, fmt.Errorf("%s: %w", tap.Error, errRecorded)
				}
				return readmodeltest.Return(t, tap), nil
			}
		}
		t.Errorf("Go read %s, which Python did not read in this case", oracle)
		return nil, errRecorded
	}
	return readmodel.OwnerFacts{
		TimeZone: func() (*string, error) {
			v, err := find(oracleZone, func(map[string]any) bool { return true })
			if err != nil || v == nil {
				return nil, err
			}
			s := asString(v)
			return &s, nil
		},
		SuggestableVoices: func() (map[string]bool, error) {
			v, err := find(oracleVoices, func(map[string]any) bool { return true })
			if err != nil {
				return nil, err
			}
			allowed := map[string]bool{}
			for _, id := range asList(v) {
				allowed[asString(id)] = true
			}
			return allowed, nil
		},
		Overlay: func(id string, _ any) ([]any, error) {
			v, err := find(oracleOverlay, func(in map[string]any) bool { return in["conversation_id"] == id })
			if err != nil {
				return nil, err
			}
			return asList(v), nil
		},
	}
}
