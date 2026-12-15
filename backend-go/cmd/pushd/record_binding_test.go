package main

import (
	"errors"
	"io/fs"
	"maps"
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

// C2's settings come from Python's environment names and defaults: the refusal stamp is on
// only when unset or "true", native wake and the pipeline ledger are kill switches that
// default on, the ledger TTL is clamped to [26 h, 7 d], and the pod and stage are required.
func TestRecordSettingsFollowPythonsEnvironment(t *testing.T) {
	t.Parallel()
	base := map[string]string{"HOSTNAME": "prod-omi-pushd-0", "OMI_ENV_STAGE": "prod"}
	with := func(extra map[string]string) map[string]string {
		values := maps.Clone(base)
		maps.Copy(values, extra)
		return values
	}
	s, err := readRecordSettings(env(base))
	if err != nil {
		t.Fatal(err)
	}
	if !s.config.RefusedStamp || !s.config.NativeWake || s.config.LedgerTTL != 26*time.Hour || s.config.Stage != "prod" ||
		s.pod != "prod-omi-pushd-0" || s.config.RecoveryPolicy != nil {
		t.Fatalf("defaults = %+v", s)
	}
	for _, tc := range []struct {
		name  string
		extra map[string]string
		check func(recordSettings) bool
	}{
		{"stamp set empty is off", map[string]string{"RECORD_SEAL_REFUSED_STAMP_ENABLED": ""}, func(s recordSettings) bool { return !s.config.RefusedStamp }},
		{"stamp other word is off", map[string]string{"RECORD_SEAL_REFUSED_STAMP_ENABLED": "on"}, func(s recordSettings) bool { return !s.config.RefusedStamp }},
		{"wake killed", map[string]string{"PUSHER_RECORD_SEAL_WAKE_ENABLED": "off"}, func(s recordSettings) bool { return !s.config.NativeWake }},
		{"ledger off", map[string]string{"PIPELINE_LEDGER": "false"}, func(s recordSettings) bool { return s.config.LedgerTTL == 0 }},
		{"ledger floor", map[string]string{"PIPELINE_LEDGER_TERMINAL_TTL_SECONDS": "60"}, func(s recordSettings) bool { return s.config.LedgerTTL == 26*time.Hour }},
		{"ledger ceiling", map[string]string{"PIPELINE_LEDGER_TERMINAL_TTL_SECONDS": "9999999"}, func(s recordSettings) bool { return s.config.LedgerTTL == 7*24*time.Hour }},
		{"lease names", map[string]string{
			"RECORD_TOKEN_LEASE_MODE": "serve", "RECORD_TOKEN_LEASE_SECONDS": "1800",
			"RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT": "5", "RECORD_TOKEN_LEASE_MODE_SERVE_UID_SHA256S": "ab",
			"RECORD_TOKEN_LEASE_DEPLOYED_AT": "1",
		}, func(s recordSettings) bool {
			return s.leases == pushdrecord.LeaseSettings{Mode: "serve", Seconds: "1800", ServePercent: "5", ServeUIDSHA256s: "ab", DeployedAt: "1"}
		}},
	} {
		got, err := readRecordSettings(env(with(tc.extra)))
		if err != nil || !tc.check(got) {
			t.Fatalf("%s: %+v, %v", tc.name, got, err)
		}
	}
	for _, missing := range []map[string]string{{"HOSTNAME": ""}, {"OMI_ENV_STAGE": ""}, {"OMI_ENV_STAGE": "local"}} {
		if _, err := readRecordSettings(env(with(missing))); err == nil {
			t.Fatalf("%v must refuse live custody", missing)
		}
	}
}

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
	s := recordSettings{pod: "prod-omi-pushd-0", config: pushdrecord.Config{Stage: "prod"}}
	missing := func(string) ([]byte, error) { return nil, fs.ErrNotExist }
	if _, err := openRecordStore(nil, s, missing, newMetrics()); !errors.Is(err, fs.ErrNotExist) {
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
