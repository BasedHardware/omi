package homemode

import (
	"fmt"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// TestRecordedPythonTaps replays every homemode tap recorded from Python against the case's
// own seeded state (given.env, given.redis, given.firestore). Each fact must equal Python's, and
// each read_page tap must choose Python's read: arm, cutoff, show_held, offset and cursor, with
// the facts Go reads for it equal to the ones Python read.
func TestRecordedPythonTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	passed := 0
	for i, tap := range taps {
		name := fmt.Sprintf("%04d_%s_%s", i, tap.Case, tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:])
		if t.Run(name, func(t *testing.T) { checkHomeTap(t, tap) }) {
			passed++
		}
	}
	t.Logf("homemode: %d of %d Python taps pass", passed, len(taps))
}

// recorded is one case's stores as ReadFacts sees them.
type recorded struct {
	given readmodeltest.Given
	owner string
}

func loadRecorded(t *testing.T, caseID string) recorded {
	t.Helper()
	g := readmodeltest.LoadGiven(t, caseID)
	owner := ""
	for path := range g.Documents {
		parts := strings.Split(path, "/")
		if parts[0] != "users" || len(parts) < 2 {
			continue
		}
		if owner != "" && owner != parts[1] {
			t.Fatalf("%s: two owners %s and %s", caseID, owner, parts[1])
		}
		owner = parts[1]
	}
	return recorded{given: g, owner: owner}
}

func (r recorded) env(key string) (string, bool) {
	v, ok := r.given.Env[key]
	return v, ok
}

func (r recorded) reads(uid string) reads {
	doc := func(path string) func() (map[string]any, bool, error) {
		return func() (map[string]any, bool, error) {
			fields, ok := r.given.Documents[path]
			return fields, ok, nil
		}
	}
	return reads{
		exists: func(key string) (bool, error) {
			_, ok := r.given.Redis[key]
			return ok, nil
		},
		cohorts: doc("rollout_cohorts/" + uid),
		cutoff:  doc("users/" + uid + "/home_list_index/cutoff"),
	}
}

// newOwner is a fresh process's owner: empty caches, the recorded clock.
func (r recorded) newOwner(uid string) *owner {
	return &owner{id: uid, now: r.given.Clock, env: r.env, rd: r.reads(uid), c: newCaches(16, 16, 16), f: &Facts{}}
}

func checkHomeTap(t *testing.T, tap readmodeltest.Tap) {
	t.Helper()
	in := readmodeltest.Input(t, tap)
	rec := loadRecorded(t, tap.Case)
	uid := as[string](in["uid"])
	var got any
	switch tap.Oracle {
	case "routers.conversations:read_page":
		checkReadPage(t, tap, rec, in)
		return
	case "config.conversations_v3:conversations_v3_enabled":
		got = rec.newOwner(uid).v3Enabled()
	case "config.conversations_v3:v3_intake_held_out":
		got = rec.newOwner(uid).heldOut()
	case "database.home_visibility_index:enabled":
		got = rec.newOwner(uid).indexEnabled()
	case "database.home_visibility_index:audit_enabled":
		// Go serves no audit (it changes no read); this scores homemode's own primitives on
		// Python's audit_enabled: the kill switch, then the owner's bucket under the audit percent.
		o := rec.newOwner(uid)
		got = uid != "" && killSwitchOn(o.get(EnvIndexEnabled)) &&
			bucket(uid, "home-index-audit") < percent(o.get("OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT"))
	case "database.home_visibility_index:writer_fence":
		fence, ok := writerFence(rec.given.Env[EnvIndexWriterSet])
		got = nil
		if ok {
			got = fence
		}
	case "database.home_visibility_index:cutoff":
		cutoff, _ := rec.newOwner(uid).cutoff()
		got = nil
		if cutoff != nil {
			got = *cutoff
		}
	case "utils.conversations.beta_client_marker:client_seen_cached":
		got = rec.newOwner(uid).clientSeen()
	case "utils.conversations.v3.client_capability:capable_cached":
		got = rec.newOwner(uid).capable()
	default:
		t.Fatalf("unhandled oracle %s", tap.Oracle)
	}
	if tap.Error != "" {
		t.Fatalf("%s: Python raises %s; no Go counterpart handled", tap.Case, tap.Error)
	}
	readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
}

func checkReadPage(t *testing.T, tap readmodeltest.Tap, rec recorded, in map[string]any) {
	t.Helper()
	r := listRequest(t, rec, in)
	f := readFacts(r, rec.env, newCaches(16, 16, 16), rec.reads(r.Owner))
	asked := as[map[string]any](in["facts"])
	first := func(name string) any {
		values := as[[]any](asked[name])
		if len(values) == 0 {
			return nil
		}
		return values[0]
	}
	// A fact Python did not ask is false or nil in Go.
	for name, gotValue := range map[string]bool{"conversations_v3_enabled": f.V3, "v3_intake_held_out": f.HeldOut, "enabled": f.Indexed} {
		want := as[bool](first(name))
		if gotValue != want {
			t.Errorf("%s fact %s: Go %v, Python %v (asked %v)", tap.Case, name, gotValue, want, asked[name])
		}
	}
	if f.CutoffRead != "" {
		var gotCutoff any
		if f.Cutoff != nil {
			gotCutoff = *f.Cutoff
		}
		if _, ok := asked["cutoff"]; !ok || !readmodeltest.Same(gotCutoff, first("cutoff")) {
			t.Errorf("%s fact cutoff: Go %v (%s), Python %v", tap.Case, gotCutoff, f.CutoffRead, asked["cutoff"])
		}
	}

	m := Resolve(r, f)
	output, err := readmodeltest.DecodeValue(tap.Output)
	if err != nil {
		t.Fatal(err)
	}
	reads := as[[]any](as[map[string]any](output)["reads"])
	if len(reads) == 0 {
		t.Fatalf("%s: no recorded page read", tap.Case)
	}
	// The router's own read finishes last; an indexed read's inner legacy windows come first.
	want := as[map[string]any](reads[len(reads)-1])
	offset, cursor := any(int64(r.Offset)), any(nil)
	if r.Cursor != nil {
		cursor = *r.Cursor
	}
	if m.Restart {
		offset, cursor = int64(0), nil
	}
	var cutoffAt any
	if m.Cutoff != nil {
		cutoffAt = *m.Cutoff
	}
	got := map[string]any{"read": m.Arm, "offset": offset, "cursor": cursor, "cutoff_at": cutoffAt,
		"show_held": m.ShowHeld, "error": want["error"]}
	readmodeltest.Equal(t, tap, got, want)
}

// listRequest is the request get_conversations parses from the recorded query, with Python's
// defaults: limit 100, offset 0, statuses "processing,completed" (also for an empty value).
func listRequest(t *testing.T, rec recorded, in map[string]any) readmodel.ListRequest {
	t.Helper()
	r := readmodel.ListRequest{Owner: rec.owner, Limit: 100, Now: rec.given.Clock}
	statuses := "processing,completed"
	pairs := as[[]any](in["query"])
	for _, pair := range pairs {
		kv := as[[]any](pair)
		key := as[string](kv[0])
		value := as[string](kv[1])
		switch key {
		case "limit":
			r.Limit = atoi(t, value)
		case "offset":
			r.Offset = atoi(t, value)
		case "statuses":
			if value != "" {
				statuses = value
			}
		case "include_discarded":
			r.IncludeDiscarded = value == "true"
		case "sources":
			r.Sources, r.SourcesSent = splitList(value), value != ""
		case "start_date", "end_date":
			at, naive := parseDate(t, value)
			if key == "start_date" {
				r.Start, r.StartNaive = &at, naive
			} else {
				r.End, r.EndNaive = &at, naive
			}
		case "folder_id":
			r.FolderID = &value
		case "starred":
			b := value == "true"
			r.Starred = &b
		case "cursor":
			r.Cursor = &value
		default:
			t.Fatalf("unmapped query parameter %s", key)
		}
	}
	r.Statuses = strings.Split(statuses, ",")
	if mode, ok := in["mode_header"].(string); ok {
		r.HomeModeHeader = &mode
	}
	return r
}

func atoi(t *testing.T, s string) int {
	t.Helper()
	n, err := strconv.Atoi(s)
	if err != nil {
		t.Fatal(err)
	}
	return n
}

func parseDate(t *testing.T, s string) (time.Time, bool) {
	t.Helper()
	if at, err := time.Parse(time.RFC3339Nano, s); err == nil {
		return at, false
	}
	at, err := time.Parse("2006-01-02T15:04:05.999999", s)
	if err != nil {
		t.Fatalf("date %q: %v", s, err)
	}
	return at, true
}

// as is v as a T, or T's zero value when v is not one (an absent or null recorded value).
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}
