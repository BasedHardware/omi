package listenbatch

import (
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func TestSealOwnersMatchPython(t *testing.T) {
	data, err := os.ReadFile("testdata/seal_owner.json")
	if err != nil {
		t.Fatal(err)
	}
	var shared struct {
		Salt   string `json:"salt"`
		Owners []struct {
			UID    string  `json:"uid"`
			Bucket float64 `json:"bucket"`
		} `json:"owners"`
	}
	if json.Unmarshal(data, &shared) != nil || shared.Salt != SealSalt || len(shared.Owners) == 0 {
		t.Fatal("unreadable shared cases")
	}
	for _, c := range shared.Owners {
		if got := listen.Bucket(c.UID, SealSalt); got != c.Bucket {
			t.Errorf("%s is in bucket %v, want %v", c.UID, got, c.Bucket)
		}
		for _, percent := range []float64{0, 1, 10, 50, 100} {
			if got := (&FreshPolicy{SealPercent: percent}).goSeals(c.UID); got != (c.Bucket < percent) {
				t.Errorf("%s at %v%%: %v", c.UID, percent, got)
			}
		}
	}
	if (&FreshPolicy{SealPercent: 100}).goSeals("") {
		t.Error("selected an empty owner")
	}
}

func TestBatchFreshSealOwner(t *testing.T) {
	const builder, hold = "/conversation_v3_leases/builder", "legal_holds/"
	for name, c := range map[string]struct {
		percent float64
		lease   row
		hold    row
		want    any
	}{
		"off":           {0, nil, nil, nil},
		"selected":      {100, nil, nil, "go"},
		"released hold": {100, row{"paused": false}, row{"active": false}, "go"},
		"legal hold":    {100, nil, row{"active": true}, nil},
		"paused":        {100, row{"paused": true}, nil, nil},
		"backing off":   {100, row{"v3_backoff_until": now}, nil, nil},
	} {
		t.Run(name, func(t *testing.T) {
			m := newCapture(t)
			m.svc.Fresh.SealPercent = c.percent
			if c.lease != nil {
				m.set(t, m.user+builder, c.lease)
			}
			if c.hold != nil {
				m.set(t, hold+m.req.UID, c.hold)
			}
			if err := m.freshBatch(t).Producer.Claim(t.Context(), listen.Session{}); err != nil {
				t.Fatal(err)
			}
			if got := m.read(t, m.conv)["record_seal_engine"]; got != c.want {
				t.Fatalf("sealer %v, want %v", got, c.want)
			}
		})
	}
}
