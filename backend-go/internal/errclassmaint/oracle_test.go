package errclassmaint

import (
	"cmp"
	"encoding/json"
	"errors"
	"os/exec"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
)

type oracleVectors struct {
	Now          time.Time `json:"now"`
	WindowStart  time.Time `json:"window_start"`
	WindowEnd    time.Time `json:"window_end"`
	Fingerprints []struct {
		Name  string `json:"name"`
		Entry Entry  `json:"entry"`
		Want  struct {
			Fingerprint string `json:"fingerprint"`
			Label       string `json:"label"`
			Level       string `json:"level"`
		} `json:"want"`
	} `json:"fingerprints"`
	Windows []struct {
		Name     string                  `json:"name"`
		Entries  []Entry                 `json:"entries"`
		Records  map[string]rules.Record `json:"records"`
		Alerted  []string                `json:"alerted"`
		Previous []FiringLabel           `json:"previous"`
		Want     rules.Result            `json:"want"`
		Metrics  MetricChanges           `json:"metrics"`
	} `json:"windows"`
	Ticks []oracleTick `json:"ticks"`
}

type oracleTick struct {
	Name     string               `json:"name"`
	Requests []logRequest         `json:"requests"`
	Passes   [][2]json.RawMessage `json:"passes"`
	Summary  struct {
		Outcome SweepOutcome `json:"outcome"`
		Entries int          `json:"entries"`
		Classes int          `json:"classes"`
		Fired   int          `json:"fired"`
	} `json:"summary"`
	Metrics MetricChanges `json:"metrics"`
}

func oracle(t *testing.T) oracleVectors {
	t.Helper()
	cmd := exec.CommandContext(t.Context(), "python3", "-BI", "testdata/oracle.py")
	data, err := cmd.Output()
	if err != nil {
		if exit, ok := errors.AsType[*exec.ExitError](err); ok {
			t.Fatalf("Python oracle: %v\n%s", err, exit.Stderr)
		}
		t.Fatal(err)
	}
	var vectors oracleVectors
	if err := json.Unmarshal(data, &vectors); err != nil {
		t.Fatal(err)
	}
	return vectors
}

func TestPythonGoldenVectors(t *testing.T) {
	t.Parallel()
	vectors := oracle(t)
	t.Logf("Python oracle: %d window, %d fingerprint, %d tick vectors",
		len(vectors.Windows), len(vectors.Fingerprints), len(vectors.Ticks))
	if len(vectors.Windows) == 0 || len(vectors.Fingerprints) == 0 || len(vectors.Ticks) == 0 {
		t.Fatal("Python oracle produced an empty vector group")
	}
	start, end := rules.WindowBounds(vectors.Now)
	if !start.Equal(vectors.WindowStart) || !end.Equal(vectors.WindowEnd) {
		t.Fatalf("Go window [%s, %s], Python window [%s, %s]", start, end, vectors.WindowStart, vectors.WindowEnd)
	}
	for _, tc := range vectors.Fingerprints {
		t.Run("fingerprint/"+tc.Name, func(t *testing.T) {
			t.Parallel()
			got := feature(tc.Entry)
			if got.Fingerprint != tc.Want.Fingerprint || got.Label != tc.Want.Label || got.Level != tc.Want.Level {
				t.Fatalf("Go: %q %q %q; Python: %q %q %q",
					got.Fingerprint, got.Label, got.Level, tc.Want.Fingerprint, tc.Want.Label, tc.Want.Level)
			}
		})
	}
	for _, tc := range vectors.Windows {
		t.Run("window/"+tc.Name, func(t *testing.T) {
			t.Parallel()
			baseline := rules.Baseline{Records: tc.Records, Alerted: make(map[string]bool)}
			for _, fp := range tc.Alerted {
				baseline.Alerted[fp] = true
			}
			before := asJSON(t, baseline)
			got := EvaluateWindow(tc.Entries, baseline, vectors.Now)
			equalJSON(t, got, tc.Want)
			if changed := asJSON(t, baseline); changed != before {
				t.Fatalf("EvaluateWindow mutated its input: %s -> %s", before, changed)
			}
			previous := Receipt{Fired: make([]rules.Alert, 0, len(tc.Previous))}
			for _, label := range tc.Previous {
				previous.Fired = append(previous.Fired, rules.Alert{Fingerprint: label.Fingerprint, Service: label.Service})
			}
			changes := Metrics(previous, Receipt{Outcome: SweepOK, Fired: got.Fired})
			slices.SortFunc(changes.Clear, func(a, b FiringLabel) int {
				return cmp.Or(cmp.Compare(a.Fingerprint, b.Fingerprint), cmp.Compare(a.Service, b.Service))
			})
			equalJSON(t, changes, tc.Metrics)
		})
	}
	for _, tick := range vectors.Ticks {
		t.Run("tick/"+tick.Name, func(t *testing.T) {
			t.Parallel()
			checkOracleTick(t, tick, vectors.Now)
		})
	}
}

func equalJSON(t *testing.T, got, want any) {
	t.Helper()
	if a, b := asJSON(t, got), asJSON(t, want); a != b {
		t.Fatalf("Go: %s\nPython: %s", a, b)
	}
}

func asJSON(t *testing.T, value any) string {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}
