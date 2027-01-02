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

func TestBatchFreshSealOwnerAndDebt(t *testing.T) {
	for _, percent := range []float64{0, 100} {
		m := newCapture(t)
		m.svc.Fresh.SealPercent = percent
		if err := m.freshBatch(t).Producer.Claim(t.Context(), listen.Session{}); err != nil {
			t.Fatal(err)
		}
		engine := m.read(t, m.conv)["record_seal_engine"]
		facts, err := m.Raw.Collection(m.user + "/recording_facts").Documents(t.Context()).GetAll()
		if err != nil {
			t.Fatal(err)
		}
		if percent == 0 {
			if engine != nil || len(facts) != 0 {
				t.Fatalf("unselected owner marked %v with %d facts", engine, len(facts))
			}
			continue
		}
		if engine != "go" || len(facts) != 1 {
			t.Fatalf("mark %v with %d facts", engine, len(facts))
		}
		if f := facts[0].Data(); f["engine"] != "go" || f["state"] != "open" || f["conversation_id"] != newborn || f["expires_at"] == nil {
			t.Fatalf("seal debt %v", f)
		}
	}
}
