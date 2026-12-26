package entitlementstore_test

import (
	"bufio"
	"bytes"
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	phone "github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPythonAccountPlans(t *testing.T) {
	data, err := os.ReadFile("testdata/plans.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	now := time.Unix(1800000000, 0)
	bench := docstoretest.Open(t)
	plans := entitlementstore.NewPlans(bench.Store, clock.Fixed{T: now}, entitlementstore.PlanConfig{})
	lines := bufio.NewScanner(bytes.NewReader(data))
	count := 0
	for lines.Scan() {
		var c struct {
			Name  string         `json:"name"`
			User  map[string]any `json:"user"`
			ID    string         `json:"id"`
			Until int64          `json:"until"`
			Paid  bool           `json:"paid"`
			Error bool           `json:"error"`
		}
		dec := json.NewDecoder(bytes.NewReader(lines.Bytes()))
		dec.UseNumber()
		if err := dec.Decode(&c); err != nil {
			t.Fatal(err)
		}
		count++
		t.Run(c.Name, func(t *testing.T) {
			uid := "uid-test-" + c.Name
			restoreFields(t, c.User)
			path := "users/" + uid
			seed(t, bench, path, c.User)
			before, err := bench.Raw.Doc(path).Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			got, err := rules.ObserveAccountPlan(before.Data(), now)
			if (err != nil) != c.Error || got.ID != c.ID || got.PaidUntil != c.Until {
				t.Errorf("observation %+v, %v, Python %s through %d error=%t", got, err, c.ID, c.Until, c.Error)
			}
			profile, err := plans.Plan(t.Context(), apitest.CallForTest(t, uid))
			if (err != nil) != c.Error || (profile.Profile == phone.ProfilePaid) != c.Paid {
				t.Errorf("profile %+v, %v, Python paid=%t error=%t", profile, err, c.Paid, c.Error)
			}
			after, err := bench.Raw.Doc(path).Get(t.Context())
			if err != nil || !before.UpdateTime.Equal(after.UpdateTime) {
				t.Fatalf("account changed: %v", err)
			}
		})
	}
	if lines.Err() != nil || count != 43 {
		t.Fatalf("read %d cases: %v", count, lines.Err())
	}
}

func restoreFields(t *testing.T, row map[string]any) {
	t.Helper()
	for key, raw := range row {
		switch value := raw.(type) {
		case map[string]any:
			if stamp, ok := value["$timestamp"].(string); ok {
				ts, err := time.Parse(time.RFC3339, stamp)
				if err != nil {
					t.Fatal(err)
				}
				row[key] = ts
			} else {
				restoreFields(t, value)
			}
		case json.Number:
			if n, err := value.Int64(); err == nil {
				row[key] = n
				continue
			}
			n, err := value.Float64()
			if err != nil {
				t.Fatal(err)
			}
			row[key] = n
		}
	}
}
