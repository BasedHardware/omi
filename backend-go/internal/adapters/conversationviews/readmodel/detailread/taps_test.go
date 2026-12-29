package detailread

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	oracleValid      = "routers.conversations:_get_valid_conversation_by_id"
	oracleRedirected = "database.sync_conversation_snapshot:read_redirected"
	oracleRecapOn    = "config.conversations_v3:live_recap_enabled"
	oracleLive       = "database.conversations_v3_processing:read_live_summary"
	oracleRedact     = "utils.conversations.render:redact_legacy_live_recap_sections"
	oracleNotes      = "routers.conversations:present_generated_note_sections"
	oracleRepair     = "utils.llm.meeting_notes_validation:repair_note_citations"
	// corpusDir holds the HTTP cases the taps were split from; Resolve's store is their given.firestore.
	corpusDir = "../../../../../parity/corpus/conversations-read"
)

var (
	tapNow   = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC) // the recorder's pinned clock
	maskedAt = time.Date(2026, 12, 8, 12, 34, 56, 123457000, time.UTC)
)

// TestRecordedTaps replays every recorded call of the Python functions C11 ports. Resolve runs
// over the case's own seeded documents; what it is compared on is what it decides: Python's
// refusal (status and detail), or which stored row is served (its id) with its photos. The rest
// of Python's returned row is row preparation (C1, C2), which detailread does not do.
func TestRecordedTaps(t *testing.T) {
	codec := crypt.New(readmodeltest.RecorderSecret)
	taps := readmodeltest.Load(t, "testdata/goldens")
	count := map[string]int{}
	stores := map[string]*tapStore{}
	for _, tap := range taps {
		in := of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, tap)))
		count[tap.Oracle]++
		switch tap.Oracle {
		case oracleValid:
			src := storeFor(t, stores, tap.Case)
			got, err := Resolve(src, of[string](t, in["uid"]), readmodel.DetailQuery{ID: of[string](t, in["conversation_id"]), StatusPoll: true}, tapNow, noBlobAbsent, allAllowed)
			checkResolve(t, tap, got, err)
		case oracleRedirected:
			src := storeFor(t, stores, tap.Case)
			id := of[string](t, in["conversation_id"])
			first, found, err := src.Get(id)
			if err != nil || !found {
				t.Fatalf("%s: bridge row %s not seeded", tap.Case, id)
			}
			survivor, ok, err := follow(src, of[string](t, in["uid"]), id, first)
			if err != nil {
				t.Errorf("%s: follow: %v", tap.Case, err)
				continue
			}
			var gotID any
			if ok {
				gotID = survivor.Fields["id"]
			}
			var wantID any
			if want, isRow := readmodeltest.Return(t, tap).(map[string]any); isRow {
				wantID = want["id"]
			}
			readmodeltest.Equal(t, tap, gotID, wantID)
		case oracleRecapOn:
			cohort := storeFor(t, stores, tap.Case).env["CONVERSATIONS_V3_LIVE_RECAP_COHORT"]
			readmodeltest.Equal(t, tap, LiveRecap(of[string](t, in["uid"]), cohort), readmodeltest.Return(t, tap))
		case oracleLive:
			got := readLiveSummary(codec, of[string](t, in["uid"]), readmodel.Row(of[map[string]any](t, in["row"])))
			var gotAny any
			if got != nil {
				gotAny = maskTaps(got)
			}
			readmodeltest.Equal(t, tap, gotAny, readmodeltest.Return(t, tap))
		case oracleRedact:
			// Python changes conv in place and returns None.
			conv := maps.Clone(of[map[string]any](t, in["conv"]))
			redactLegacyLiveRecap(conv)
			readmodeltest.Equal(t, tap, maskTaps(conv), maskTaps(afterInPlace(t, tap, in, "conv")))
		case oracleNotes:
			got := PresentNoteSections(readmodel.Row(of[map[string]any](t, in["conversation"])))
			readmodeltest.Equal(t, tap, maskTaps(map[string]any(got)), readmodeltest.Return(t, tap))
		case oracleRepair:
			// PresentNoteSections calls it with uuid_parentheticals_only=True, the only form Go ports.
			if !of[bool](t, in["uuid_parentheticals_only"]) {
				t.Errorf("%s: repair_note_citations without uuid_parentheticals_only is not ported", tap.Case)
				continue
			}
			valid := map[string]bool{}
			for _, id := range of[[]any](t, in["valid_ids"]) {
				valid[of[string](t, id)] = true
			}
			text, ids := repairNoteCitations(of[string](t, in["text"]), valid)
			recovered := make([]any, len(ids))
			for i, id := range ids {
				recovered[i] = id
			}
			readmodeltest.Equal(t, tap, []any{text, recovered}, readmodeltest.Return(t, tap))
		default:
			t.Errorf("%s: oracle %s has no Go step", tap.Case, tap.Oracle)
		}
	}
	t.Logf("%d taps replayed: %v", len(taps), count)
}

// TestRecordedLiveSummary composes the exported LiveSummary on every detail case: from the row
// Python redacted (or read the live preview for), with live_recap_enabled's answer, it must
// give Python's result with live_summary and v3_live_summary dropped.
func TestRecordedLiveSummary(t *testing.T) {
	codec := crypt.New(readmodeltest.RecorderSecret)
	taps := readmodeltest.Load(t, "testdata/goldens", oracleRecapOn, oracleLive, oracleRedact)
	composed := 0
	for i, tap := range taps {
		if tap.Oracle != oracleRecapOn {
			continue
		}
		if i+1 >= len(taps) || taps[i+1].Case != tap.Case || taps[i+1].Oracle == oracleRecapOn {
			t.Fatalf("%s: live_recap_enabled tap %d not followed by its block", tap.Case, i)
		}
		on := of[bool](t, readmodeltest.Return(t, tap))
		next := taps[i+1]
		in := of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, next)))
		var row, want map[string]any
		switch {
		case on && next.Oracle == oracleLive:
			row = of[map[string]any](t, in["row"])
			want = maps.Clone(row)
			delete(want, "live_summary")
			delete(want, "v3_live_summary")
			if preview, ok := readmodeltest.Return(t, next).(map[string]any); ok {
				want["live_summary"] = preview
			}
		case !on && next.Oracle == oracleRedact:
			row = of[map[string]any](t, in["conv"])
			want = maps.Clone(afterInPlace(t, next, of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, next))), "conv"))
			delete(want, "live_summary")
			delete(want, "v3_live_summary")
		default:
			t.Fatalf("%s: live_recap_enabled %v followed by %s", tap.Case, on, next.Oracle)
		}
		got := LiveSummary(readmodel.Row(row), codec, of[string](t, readmodeltest.Input(t, tap)["uid"]), on)
		readmodeltest.Equal(t, next, maskTaps(map[string]any(got)), maskTaps(want))
		composed++
	}
	t.Logf("%d detail live-summary blocks composed", composed)
}

func checkResolve(t *testing.T, tap readmodeltest.Tap, got readmodel.Stored, err error) {
	t.Helper()
	switch {
	case strings.HasPrefix(tap.Error, "HTTPException: "):
		var refusal RefusalError
		if !errors.As(err, &refusal) {
			t.Errorf("%s: Python answered %s, Go %v", tap.Case, tap.Error, err)
			return
		}
		readmodeltest.Equal(t, tap, refusalText(refusal), tap.Error)
	case tap.Error == "MultipartTranscriptUnreadable":
		// Python raises while preparing the row (a transcript part is missing), after it found the
		// row. Resolve finds the same row; the raise is storedcodec's, replayed by its own tap
		// decode_stored_transcript of this case.
		if err != nil {
			t.Errorf("%s: Go refuses (%v) a row Python found before its transcript decode raised", tap.Case, err)
			return
		}
		readmodeltest.Equal(t, tap, got.Fields["id"], readmodeltest.Input(t, tap)["conversation_id"])
	case tap.Error != "":
		t.Errorf("%s: unexpected Python raise %s", tap.Case, tap.Error)
	case err != nil:
		t.Errorf("%s: Python served the row, Go: %v", tap.Case, err)
	default:
		want := of[map[string]any](t, readmodeltest.Return(t, tap))
		readmodeltest.Equal(t, tap,
			map[string]any{"id": got.Fields["id"], "photos": got.Fields["photos"]},
			map[string]any{"id": want["id"], "photos": want["photos"]})
	}
}

// afterInPlace is an argument as the oracle left it: the recorded mutation, or the input
// unchanged when the recorder saw none.
func afterInPlace(t *testing.T, tap readmodeltest.Tap, in map[string]any, name string) map[string]any {
	t.Helper()
	if readmodeltest.Return(t, tap) != nil {
		t.Fatalf("%s %s: returned a value; it changes %s in place", tap.Case, tap.Oracle, name)
	}
	if changed, ok := readmodeltest.Mutated(t, tap)[name].(map[string]any); ok {
		return of[map[string]any](t, unmaskTaps(changed))
	}
	return of[map[string]any](t, in[name])
}

func refusalText(r RefusalError) string {
	return "HTTPException: " + strconv.Itoa(r.Status) + " " + r.Detail
}

// tapStore is a case's seeded documents for one owner tree, as a readmodel.Source.
type tapStore struct {
	docs map[string]map[string]any // full path -> fields
	env  map[string]string
	uid  string
}

func storeFor(t *testing.T, stores map[string]*tapStore, name string) *tapStore {
	t.Helper()
	if s, ok := stores[name]; ok {
		return s
	}
	raw, err := os.ReadFile(filepath.Join(corpusDir, name+".json"))
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	var c struct {
		Given struct {
			Env       map[string]string          `json:"env"`
			Firestore map[string]json.RawMessage `json:"firestore"`
		} `json:"given"`
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	s := &tapStore{docs: map[string]map[string]any{}, env: c.Given.Env}
	for path, doc := range c.Given.Firestore {
		v, err := readmodeltest.DecodeValue(json.RawMessage(`{"mapValue":` + string(doc) + `}`))
		if err != nil {
			t.Fatalf("%s %s: %v", name, path, err)
		}
		s.docs[path] = of[map[string]any](t, v)
		if parts := strings.Split(path, "/"); len(parts) == 4 && parts[2] == "conversations" {
			if s.uid != "" && s.uid != parts[1] {
				t.Fatalf("%s: conversations of two owners", name)
			}
			s.uid = parts[1]
		}
	}
	stores[name] = s
	return s
}

func (s *tapStore) prefix() string { return "users/" + s.uid + "/" }

func (s *tapStore) Window(readmodel.Query, func(readmodel.Stored) (bool, error)) error {
	return errors.New("not on the detail path")
}

func (s *tapStore) Hydrate([]string, []string) (map[string]readmodel.Stored, error) {
	return nil, errors.New("not on the detail path")
}

func (s *tapStore) Get(id string) (readmodel.Stored, bool, error) {
	fields, ok := s.docs[s.prefix()+"conversations/"+id]
	if !ok {
		return readmodel.Stored{}, false, nil
	}
	return readmodel.Stored{ID: id, Fields: maps.Clone(fields)}, true, nil
}

func (s *tapStore) Tombstoned(id string) (bool, error) {
	_, ok := s.docs[s.prefix()+"deleted_conversations/"+id]
	return ok, nil
}

// Photos is the photo documents in id order, each with its document id (the store adds it).
func (s *tapStore) Photos(id string) ([]any, error) {
	under := s.prefix() + "conversations/" + id + "/photos/"
	var paths []string
	for path := range s.docs {
		if strings.HasPrefix(path, under) && !strings.Contains(path[len(under):], "/") {
			paths = append(paths, path)
		}
	}
	sort.Strings(paths)
	out := make([]any, 0, len(paths))
	for _, path := range paths {
		photo := maps.Clone(s.docs[path])
		photo["id"] = path[len(under):]
		out = append(out, photo)
	}
	return out, nil
}

// Subscription: no case seeds a subscription, so every owner reads as free.
func (s *tapStore) Subscription(time.Time) (active, paid bool, err error) {
	if user, ok := s.docs["users/"+s.uid]; ok {
		if _, has := user["subscription"]; has {
			return false, false, errors.New("a seeded subscription is not replayed here")
		}
	}
	return false, false, nil
}

func unmaskTaps(v any) any {
	switch x := v.(type) {
	case string:
		if x == readmodeltest.ServerTimestamp {
			return maskedAt
		}
	case map[string]any:
		for k, e := range x {
			x[k] = unmaskTaps(e)
		}
	case []any:
		for i, e := range x {
			x[i] = unmaskTaps(e)
		}
	}
	return v
}

func maskTaps(v any) any {
	switch x := v.(type) {
	case time.Time:
		if x.Equal(maskedAt) {
			return readmodeltest.ServerTimestamp
		}
	case map[string]any:
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = maskTaps(e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = maskTaps(e)
		}
		return out
	}
	return v
}

// of is v as a T, or the test stops: a recorded value of another type is a corpus change.
func of[T any](tb testing.TB, v any) T {
	tb.Helper()
	x, ok := v.(T)
	if !ok {
		tb.Fatalf("goldens: %T where %T was expected", v, x)
	}
	return x
}
