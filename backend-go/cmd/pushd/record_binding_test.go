package main

import (
	"errors"
	"io/fs"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The real C1 and C2 types satisfy the custody session's ports.
var (
	_ windowBuffer = (*pushd.WindowBuffer)(nil)
	_ recordTokens = recordStore{}
)

// recordStore converts C2's seal outcome and fractional lease seconds to the session's types.
func TestRecordStoreConvertsLeaseAndSeal(t *testing.T) {
	t.Parallel()
	r := recordStore{pushdrecord.Store{Leases: pushdrecord.LeaseSettings{Mode: "serve", Seconds: "3600.5", ServePercent: "100"}}}
	if got := r.Lease("u"); !got.Active || !got.Serving || got.Duration != 3600*time.Second+500*time.Millisecond {
		t.Fatalf("lease = %+v", got)
	}
	if sealOutcome(pushdrecord.ProducerPending) != sealProducerPending || sealOutcome(pushdrecord.Sealed) != sealDone {
		t.Fatal("seal outcomes must keep Python's vocabulary")
	}
}

// Without /proc there is no process start, and a token that can never be proven dead is
// never minted: live custody refuses to open.
func TestRecordStoreRefusesWithoutAProducerIdentity(t *testing.T) {
	t.Parallel()
	s, err := readRecordSettings(env(map[string]string{"HOSTNAME": "prod-omi-pushd-0", "OMI_ENV_STAGE": "prod"}))
	if err != nil {
		t.Fatal(err)
	}
	missing := func(string) ([]byte, error) { return nil, fs.ErrNotExist }
	if _, err = openRecordStore(nil, s, missing, newMetrics()); !errors.Is(err, fs.ErrNotExist) {
		t.Fatalf("missing /proc = %v", err)
	}
	stat := func(name string) ([]byte, error) {
		if name == "/proc/stat" {
			return []byte("cpu 0\nbtime 1000\n"), nil
		}
		return []byte("1 (pushd) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1 0 5000 0"), nil
	}
	m := newMetrics()
	tokens, err := openRecordStore(nil, s, stat, m)
	if err != nil {
		t.Fatal(err)
	}
	store, ok := tokens.(recordStore)
	if !ok {
		t.Fatalf("tokens = %T", tokens)
	}
	if got := store.Producer; got.Pod != "prod-omi-pushd-0" || got.StartedAt != 1050 {
		t.Fatalf("producer = %+v", got)
	}
	// D4: with no admission_fallback port the recovery policy refuses, and counts it.
	if policy := store.Config.RecoveryPolicy("u", true); policy != nil || value(m.custodyRecoveryRefused) != 1 {
		t.Fatalf("recovery policy = %v, refused = %v", policy, value(m.custodyRecoveryRefused))
	}
}
