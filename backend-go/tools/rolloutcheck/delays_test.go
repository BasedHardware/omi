package main

// The rollout-delay ratchet (ruling: R-20261215-01): rollout gates are physics, not hours.
// It reads the deploy contracts and runbooks under backend-go/deploy, so `make check` refuses
// a longer stage window, an extra wave rung or a bare-hour hold that names no clock.

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
)

const maxBareHoldMinutes = 15 // Tier 1; a longer hold names a PHYSICS: clock or a ruling.

var (
	deployDir     = filepath.Join("..", "..", "deploy")
	defaultStages = []int{0, 10, 100}
)

var (
	holdDuration = `(?:(\d+(?:\.\d+)?)\s*-?\s*(h|hr|hrs|hours?|d|days?|weeks?|min|mins|minutes?)\b|\b(?:one|a|another|one more)\s+(day|week|hour)\b)`
	holdWord     = `(?:^|[^-\w])(?:soak\w*|hold(?:s|ing)? for|bake\w*|clean(?: at| for)?|without rollback|rolling|after at least|for a stage decision)(?:[^-\w]|$)`
	holdPattern  = regexp.MustCompile(`(?i)(?:` + holdWord + `[^.;]{0,60}?` + holdDuration + `|` + holdDuration + `[^.;]{0,40}?` + holdWord + `)`)
	durationOnly = regexp.MustCompile(`(?i)` + holdDuration)
	holdMarker   = regexp.MustCompile(`PHYSICS:|physics-clock|ruling: R-\d{8}-\d{2}`)
	listItem     = regexp.MustCompile(`^\s*(?:\d+\.|[-*])\s`)
	unitMinutes  = map[string]float64{"h": 60, "hr": 60, "hrs": 60, "hour": 60, "hours": 60, "d": 1440, "day": 1440,
		"days": 1440, "week": 10080, "weeks": 10080, "min": 1, "mins": 1, "minute": 1, "minutes": 1}
)

// chunks splits Markdown into paragraphs and list items, so a marker covers only its own hold.
func chunks(text string) []string {
	var out, cur []string
	flush := func() {
		if len(cur) > 0 {
			out = append(out, strings.Join(cur, " "))
		}
		cur = nil
	}
	for line := range strings.SplitSeq(text, "\n") {
		switch {
		case strings.TrimSpace(line) == "":
			flush()
		case listItem.MatchString(line):
			flush()
			cur = []string{line}
		default:
			cur = append(cur, line)
		}
	}
	flush()
	return out
}

// bareHolds returns each hold longer than maxBareHoldMinutes in a chunk with no marker. The
// duration pattern only matches digits, so its number always parses.
func bareHolds(chunk string) []string {
	if holdMarker.MatchString(chunk) {
		return nil
	}
	var found []string
	for _, hold := range holdPattern.FindAllString(chunk, -1) {
		longest := 0.0
		for _, d := range durationOnly.FindAllStringSubmatch(hold, -1) {
			minutes := unitMinutes[strings.ToLower(d[3])]
			if d[1] != "" {
				if n, err := strconv.ParseFloat(d[1], 64); err == nil {
					minutes = n * unitMinutes[strings.ToLower(d[2])]
				}
			}
			longest = max(longest, minutes)
		}
		if longest > maxBareHoldMinutes {
			found = append(found, strings.TrimSpace(hold))
		}
	}
	return found
}

func TestBareHoldDetector(t *testing.T) {
	for _, held := range []string{
		"Once 100% has passed a full gate window and one more day without rollback, delete it.",
		"6. Soak for 24 h against the prior day:",
		"with a window that ended at least 5 minutes ago (60 minutes for a stage decision):",
		"8. `ro-prod`, decision: after at least 60 minutes, `wave_observe.py` over the window",
		"until backend-sync's rolling 7-day p99.9 peak concurrency is at most 50%",
		"fast-track `10% for 1h, clean -> 100%`",
	} {
		if len(bareHolds(held)) == 0 {
			t.Errorf("not flagged: %q", held)
		}
	}
	for _, fine := range []string{
		"6. Soak for 15 min against the prior day:",
		"Once 100% has run 2 h clean (`ruling: R-20261215-01`), delete it.",
		"Hold 2 h at 10% (PHYSICS: the nightly batch runs once a day).",
		"the wait call returns DONE or gives up after about 2 minutes",
		"429s: 5 a day in all, all receipts-wait",
		"Shape replay (24 h of load-balancer logs read at ro-prod)",
	} {
		if got := bareHolds(fine); len(got) > 0 {
			t.Errorf("flagged %q in %q", got, fine)
		}
	}
}

func TestDeployDocsHaveNoBareHourHolds(t *testing.T) {
	readmes, err := filepath.Glob(filepath.Join(deployDir, "*", "README.md"))
	if err != nil || len(readmes) == 0 {
		t.Fatalf("no deploy READMEs under %s: %v", deployDir, err)
	}
	// A binary's README carries its rollout section (deploy/pushd links cmd/pushd#rollout).
	binaries, err := filepath.Glob(filepath.Join("..", "..", "cmd", "*", "README.md"))
	if err != nil || len(binaries) == 0 {
		t.Fatalf("no cmd READMEs: %v", err)
	}
	readmes = append(readmes, binaries...)
	scripts, err := filepath.Glob(filepath.Join(deployDir, "apid", "*.py"))
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range append(readmes, scripts...) {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		parts := chunks(string(body))
		if strings.HasSuffix(path, ".py") {
			parts = strings.Split(string(body), "\n")
		}
		for _, part := range parts {
			for _, hold := range bareHolds(part) {
				t.Errorf("%s: bare hold %q over %d min: name a PHYSICS: clock or a `ruling: R-` ID (ruling: R-20261215-01)",
					path, hold, maxBareHoldMinutes)
			}
		}
	}
}

func TestApidStageWindowsAreShort(t *testing.T) {
	var canary struct {
		SLO struct {
			MinWindowMinutes *float64 `json:"minWindowMinutes"`
		} `json:"slo"`
	}
	readJSON(t, filepath.Join(deployDir, "apid", "canary.json"), &canary)
	if canary.SLO.MinWindowMinutes == nil || *canary.SLO.MinWindowMinutes > maxBareHoldMinutes {
		t.Errorf("canary.json slo.minWindowMinutes must be set and at most %d", maxBareHoldMinutes)
	}

	type slo struct {
		MinWindowMinutes *float64 `json:"minWindowMinutes"`
	}
	var waves struct {
		Stages       []int `json:"stages"`
		SLOOverrides slo   `json:"sloOverrides"`
		Waves        []struct {
			Name               string `json:"name"`
			Stages             []int  `json:"stages"`
			SLO                slo    `json:"slo"`
			PhysicsClockReason string `json:"physicsClockReason"`
		} `json:"waves"`
	}
	readJSON(t, filepath.Join(deployDir, "apid", "waves.json"), &waves)
	if len(waves.Waves) == 0 {
		t.Fatal("waves.json lists no waves")
	}
	if !slices.Equal(waves.Stages, defaultStages) {
		t.Errorf("waves.json default stages %v: must be %v", waves.Stages, defaultStages)
	}
	if w := waves.SLOOverrides.MinWindowMinutes; w != nil && *w > maxBareHoldMinutes {
		t.Errorf("waves.json sloOverrides.minWindowMinutes %v over %d", *w, maxBareHoldMinutes)
	}
	for _, w := range waves.Waves {
		if m := w.SLO.MinWindowMinutes; m != nil && *m > maxBareHoldMinutes {
			t.Errorf("wave %s: slo.minWindowMinutes %v over %d", w.Name, *m, maxBareHoldMinutes)
		}
		if w.Stages != nil && !slices.Equal(w.Stages, defaultStages) && strings.TrimSpace(w.PhysicsClockReason) == "" {
			t.Errorf("wave %s: stages %v differ from %v without physicsClockReason", w.Name, w.Stages, defaultStages)
		}
	}
}

func readJSON(t *testing.T, path string, into any) {
	t.Helper()
	body, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(body, into); err != nil {
		t.Fatalf("%s: %v", path, err)
	}
}
