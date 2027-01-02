package rules

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
	"time"
)

// firestoreValue turns a decoded JSON value into what the Firestore client returns for it.
func firestoreValue(value any) any {
	switch v := value.(type) {
	case json.Number:
		if IsIntegerLiteral(v) {
			if out, err := v.Int64(); err == nil {
				return out
			}
		}
		out, err := v.Float64()
		if err != nil {
			return v.String()
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = firestoreValue(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for index, item := range v {
			out[index] = firestoreValue(item)
		}
		return out
	default:
		return value
	}
}

type miscVectors struct {
	Versions []struct {
		A       string  `json:"a"`
		B       string  `json:"b"`
		Compare int     `json:"compare"`
		TupleA  []int64 `json:"tuple_a"`
	} `json:"versions"`
	CSATConfigs []struct {
		Raw        map[string]any `json:"raw"`
		Normalized map[string]any `json:"normalized"`
	} `json:"csat_configs"`
	Notices []struct {
		Payload *string        `json:"payload"`
		Notice  map[string]any `json:"notice"`
	} `json:"notices"`
	AppBuilds []struct {
		Values []string `json:"values"`
		Build  string   `json:"build"`
	} `json:"app_builds"`
	Canonical []struct {
		Value any    `json:"value"`
		Text  string `json:"text"`
	} `json:"canonical"`
}

// TestGeneratedTablesMatchPythonSource fails when backend/config/client_telemetry.py changed
// after rules/tables_gen.go was generated: rerun gen/gen_tables.py and gen/gen_vectors.py.
func TestGeneratedTablesMatchPythonSource(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../../../../backend/config/client_telemetry.py")
	if err != nil {
		t.Fatalf("read the Python contract: %v", err)
	}
	if got := sha256Hex(raw); got != TablesSourceSHA256 {
		t.Fatalf("config/client_telemetry.py is %s but the tables were generated from %s", got, TablesSourceSHA256)
	}
}

func TestCanonicalJSONMatchesPythonDumps(t *testing.T) {
	t.Parallel()
	var vectors miscVectors
	loadVectors(t, "misc.json", &vectors)
	for _, tc := range vectors.Canonical {
		if got := CanonicalJSON(tc.Value); got != tc.Text {
			t.Errorf("got %s, Python gives %s", got, tc.Text)
		}
	}
}

func TestCompareVersionsMatchesPython(t *testing.T) {
	t.Parallel()
	var vectors miscVectors
	loadVectors(t, "misc.json", &vectors)
	if len(vectors.Versions) < 300 {
		t.Fatalf("only %d version pairs", len(vectors.Versions))
	}
	for _, tc := range vectors.Versions {
		if got := CompareVersions(tc.A, tc.B); got != tc.Compare {
			t.Errorf("compare(%q, %q) = %d, Python gives %d", tc.A, tc.B, got, tc.Compare)
		}
		parsed := parseVersion(tc.A)
		tuple := []int64{parsed.semantic[0], parsed.semantic[1], parsed.semantic[2], parsed.build}
		if !slices.Equal(tuple, tc.TupleA) {
			t.Errorf("tuple(%q) = %v, Python gives %v", tc.A, tuple, tc.TupleA)
		}
	}
}

func TestCSATClampsLargeFiniteValues(t *testing.T) {
	t.Parallel()
	c := NormalizeCSATConfig(map[string]any{"question_threshold": -1e30, "comment_max_score": 1e30, "revision": 1e30})
	if c.QuestionThreshold != 1 || c.CommentMaxScore != 5 || c.Revision != 1_000_000_000 {
		t.Fatalf("unexpected config: %+v", c)
	}
}

func TestNormalizeCSATConfigMatchesPython(t *testing.T) {
	t.Parallel()
	var vectors miscVectors
	loadVectors(t, "misc.json", &vectors)
	for _, tc := range vectors.CSATConfigs {
		doc := as[map[string]any](firestoreValue(tc.Raw))
		got := NormalizeCSATConfig(doc)
		rendered := map[string]any{
			"enabled": got.Enabled, "title": got.Title, "body": got.Body, "thank_you_text": got.ThankYouText,
			"refer_cta_text": got.ReferCTAText, "question_threshold": got.QuestionThreshold,
			"comment_max_score": got.CommentMaxScore, "revision": got.Revision,
		}
		if g, w := CanonicalJSON(rendered), CanonicalJSON(tc.Normalized); g != w {
			t.Errorf("raw %v\n got %s\nwant %s", tc.Raw, g, w)
		}
	}
}

func TestParseNoticeMatchesPython(t *testing.T) {
	t.Parallel()
	var vectors miscVectors
	loadVectors(t, "misc.json", &vectors)
	for _, tc := range vectors.Notices {
		payload := ""
		if tc.Payload != nil {
			payload = *tc.Payload
		}
		got, ok := ParseNotice(payload)
		if ok != (tc.Notice != nil) {
			t.Errorf("payload %q: parsed %v, Python %v", payload, ok, tc.Notice != nil)
			continue
		}
		if !ok {
			continue
		}
		rendered := map[string]any{
			"id": got.ID, "title": got.Title, "body": got.Body, "show_until": IsoZ(got.ShowUntil),
			"cta_text": got.CtaText, "cta_url": got.CtaURL,
		}
		if g, w := CanonicalJSON(rendered), CanonicalJSON(tc.Notice); g != w {
			t.Errorf("payload %q\n got %s\nwant %s", payload, g, w)
		}
	}
}

func TestNoticeIsActiveOnlyBeforeItsStopAndNamesItsIDs(t *testing.T) {
	t.Parallel()
	before := time.Date(2026, 12, 6, 9, 59, 59, 0, time.UTC)
	if notice, ok := ActiveNotice("", before); !ok || notice.ID != "maintenance-2026-12-05" {
		t.Fatalf("default notice before its stop: %v %v", notice.ID, ok)
	}
	if _, ok := ActiveNotice("", before.Add(time.Second)); ok {
		t.Fatal("a notice at its stop time is still shown")
	}
	payload := `{"id":"m1","title":"T","body":"B","show_until":"2026-12-20T10:00:00Z"}`
	if got := NoticeIDs(payload); !slices.Equal(got, []string{"maintenance-2026-12-05", "m1"}) {
		t.Fatalf("ids %v", got)
	}
	if got := NoticeIDs("not json"); !slices.Equal(got, []string{"maintenance-2026-12-05"}) {
		t.Fatalf("ids for a bad payload %v", got)
	}
}

// TestAppBuildDoesNotDependOnProcessHistory replays sanitize_app_build from a fresh Python
// process, then shows the Go rule gives the same answer after any number of other builds
// (Python's process-lifetime cap of 128 distinct builds is not ported: DESIGN.md T6).
func TestAppBuildDoesNotDependOnProcessHistory(t *testing.T) {
	t.Parallel()
	var vectors miscVectors
	loadVectors(t, "misc.json", &vectors)
	for range 2 {
		for _, tc := range vectors.AppBuilds {
			if got := AppBuild(tc.Values...); got != tc.Build {
				t.Errorf("AppBuild(%q) = %q, Python gives %q", tc.Values, got, tc.Build)
			}
		}
		for build := range 300 {
			AppBuild(time.Unix(int64(build), 0).UTC().Format("150405"))
		}
	}
}
