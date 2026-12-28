package rules

import (
	"os"
	"slices"
	"testing"
)

// The fleet contract documents are read from the Python tree, so these tests always run
// against the schema the serving backend validates with.
const pythonTelemetryDir = "../../../../../backend/telemetry/"

func loadFleetContract(t *testing.T) (FleetRegistry, FleetSchema) {
	t.Helper()
	rawRegistry, err := os.ReadFile(pythonTelemetryDir + "fleet_registry.json")
	if err != nil {
		t.Fatalf("read registry: %v", err)
	}
	rawSchema, err := os.ReadFile(pythonTelemetryDir + "fleet_schema.json")
	if err != nil {
		t.Fatalf("read schema: %v", err)
	}
	registry, err := ParseFleetRegistry(rawRegistry)
	if err != nil {
		t.Fatalf("parse registry: %v", err)
	}
	schema, err := ParseFleetSchema(rawSchema)
	if err != nil {
		t.Fatalf("parse schema: %v", err)
	}
	return registry, schema
}

func pythonFleetSummary(s FleetSummary) map[string]any {
	counters := []any{}
	for _, c := range s.Counters {
		counters = append(counters, map[string]any{"event": c.Event, "outcome": c.Outcome, "count": c.Count})
	}
	histograms := []any{}
	for _, h := range s.Histograms {
		counts := []any{}
		for _, count := range h.Counts {
			counts = append(counts, count)
		}
		histograms = append(histograms, map[string]any{"name": h.Name, "counts": counts})
	}
	return map[string]any{"platform": s.Platform, "build_channel": s.BuildChannel, "counters": counters, "histograms": histograms}
}

func expectedFleetSummary(summary map[string]any) map[string]any {
	counters := as[[]any](summary["counters"])
	histograms := []any{}
	raw := as[[]any](summary["histograms"])
	for _, item := range raw {
		hist := as[map[string]any](item)
		counts := []any{}
		buckets := as[[]any](hist["buckets"])
		for _, bucket := range buckets {
			b := as[map[string]any](bucket)
			counts = append(counts, b["count"])
		}
		histograms = append(histograms, map[string]any{"name": hist["name"], "counts": counts})
	}
	return map[string]any{
		"platform": summary["platform"], "build_channel": summary["build_channel"], "counters": counters,
		"histograms": histograms,
	}
}

func countsAsAny(counts map[string]float64) map[string]any {
	out := map[string]any{}
	for state, count := range counts {
		out[state] = int64(count)
	}
	return out
}

// TestValidateFleetSummaryMatchesThePythonContract replays testdata/fleet.json, produced by
// config.fleet_telemetry.validate_summary with the real schema and registry: every accepted
// beacon yields the same clamped counts and every refused beacon the same single reason.
func TestValidateFleetSummaryMatchesThePythonContract(t *testing.T) {
	t.Parallel()
	registry, schema := loadFleetContract(t)
	var vectors struct {
		Now   string `json:"now"`
		Cases []struct {
			Name    string `json:"name"`
			Payload any    `json:"payload"`
			Expect  struct {
				Reason  string         `json:"reason"`
				Clamped bool           `json:"clamped"`
				Summary map[string]any `json:"summary"`
			} `json:"expect"`
		} `json:"cases"`
	}
	loadVectors(t, "fleet.json", &vectors)
	now := mustTime(t, vectors.Now)
	if len(vectors.Cases) < 40 {
		t.Fatalf("only %d cases: the corpus was truncated", len(vectors.Cases))
	}
	for _, tc := range vectors.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			summary, reason := ValidateFleetSummary(tc.Payload, registry, schema, now)
			if string(reason) != tc.Expect.Reason {
				t.Fatalf("reason %q, Python gives %q", reason, tc.Expect.Reason)
			}
			if reason != "" {
				return
			}
			if summary.Clamped != tc.Expect.Clamped {
				t.Fatalf("clamped %v, Python gives %v", summary.Clamped, tc.Expect.Clamped)
			}
			if g, w := CanonicalJSON(pythonFleetSummary(summary)), CanonicalJSON(expectedFleetSummary(tc.Expect.Summary)); g != w {
				t.Fatalf("summary differs\n got %s\nwant %s", g, w)
			}
			_, wantBacklog := tc.Expect.Summary["sync_backlog"]
			if (summary.Backlog != nil) != wantBacklog {
				t.Fatalf("backlog present %v, want %v", summary.Backlog != nil, wantBacklog)
			}
			if !wantBacklog {
				return
			}
			wantFiles, reported := as[map[string]any](tc.Expect.Summary["sync_backlog"])["upload_files"]
			if (summary.Backlog.UploadFiles != nil) != reported {
				t.Fatalf("upload files present %v, want %v", summary.Backlog.UploadFiles != nil, reported)
			}
			if reported && CanonicalJSON(countsAsAny(summary.Backlog.UploadFiles)) != CanonicalJSON(wantFiles) {
				t.Fatalf("upload files %v, want %v", summary.Backlog.UploadFiles, wantFiles)
			}
		})
	}
}

// TestFleetSchemaUsesOnlyInterpretedKeywords keeps schemaValid complete: a keyword it does
// not evaluate would silently accept what Python refuses.
func TestFleetSchemaUsesOnlyInterpretedKeywords(t *testing.T) {
	t.Parallel()
	_, schema := loadFleetContract(t)
	interpreted := []string{
		"$schema", "title", "format", // annotations
		"type", "const", "enum", "minimum", "maximum", "minLength", "maxLength", "properties", "required",
		"additionalProperties", "dependentRequired", "items", "prefixItems", "minItems", "maxItems", "contains",
		"allOf", "oneOf", "if", "then",
	}
	for _, keyword := range schema.SchemaKeywords() {
		if !slices.Contains(interpreted, keyword) {
			t.Errorf("fleet schema uses %q, which schemaValid does not evaluate", keyword)
		}
	}
}

func TestFleetReasonsAreThePythonReasons(t *testing.T) {
	t.Parallel()
	var vectors struct {
		Reasons []string `json:"reasons"`
	}
	loadVectors(t, "fleet.json", &vectors)
	got := []string{}
	for _, reason := range FleetReasons() {
		got = append(got, string(reason))
	}
	if !slices.Equal(got, vectors.Reasons) {
		t.Fatalf("reasons %v, Python has %v", got, vectors.Reasons)
	}
}

func TestFleetBuildBandNamesOnlyRegisteredBuilds(t *testing.T) {
	t.Parallel()
	builds := []string{"1500", "1597"}
	cases := []struct{ name, build, version, want string }{
		{"a registered build header is itself", "1597", "", "1597"},
		{"a registered build in version+build is itself", "", "1.0.522+1500", "1500"},
		{"an unregistered build is older", "1400", "", "older"},
		{"the build header wins over the version", "1597", "1.0.0+1500", "1597"},
		{"a dotted desktop version has no build", "", "0.12.365", "unknown"},
		{"no headers is unknown", "", "", "unknown"},
		{"free text is unknown", "Mozilla/5.0", "", "unknown"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := FleetBuildBand(tc.build, tc.version, builds); got != tc.want {
				t.Fatalf("got %q, want %q", got, tc.want)
			}
		})
	}
}

func TestFleetBucketHitsMarkEveryEdgeAtOrAboveTheValue(t *testing.T) {
	t.Parallel()
	edges := []FleetEdge{{Le: 0}, {Le: 60}, {Le: 300}, {Inf: true}}
	if got := FleetBucketHits(edges, 60); !slices.Equal(got, []int64{0, 1, 1, 1}) {
		t.Fatalf("got %v", got)
	}
	if got := FleetBucketHits(edges, 1e9); !slices.Equal(got, []int64{0, 0, 0, 1}) {
		t.Fatalf("got %v", got)
	}
}
