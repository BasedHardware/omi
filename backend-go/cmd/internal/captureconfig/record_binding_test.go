package captureconfig

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
)

func env(values map[string]string) lookupEnv {
	return func(key string) (string, bool) { v, ok := values[key]; return v, ok }
}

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
	s, err := ReadRecordSettings(env(base))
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
		check func(RecordSettings) bool
	}{
		{"stamp set empty is off", map[string]string{"RECORD_SEAL_REFUSED_STAMP_ENABLED": ""}, func(s RecordSettings) bool { return !s.config.RefusedStamp }},
		{"stamp other word is off", map[string]string{"RECORD_SEAL_REFUSED_STAMP_ENABLED": "on"}, func(s RecordSettings) bool { return !s.config.RefusedStamp }},
		{"wake killed", map[string]string{"PUSHER_RECORD_SEAL_WAKE_ENABLED": "off"}, func(s RecordSettings) bool { return !s.config.NativeWake }},
		{"ledger off", map[string]string{"PIPELINE_LEDGER": "false"}, func(s RecordSettings) bool { return s.config.LedgerTTL == 0 }},
		{"ledger floor", map[string]string{"PIPELINE_LEDGER_TERMINAL_TTL_SECONDS": "60"}, func(s RecordSettings) bool { return s.config.LedgerTTL == 26*time.Hour }},
		{"ledger ceiling", map[string]string{"PIPELINE_LEDGER_TERMINAL_TTL_SECONDS": "9999999"}, func(s RecordSettings) bool { return s.config.LedgerTTL == 7*24*time.Hour }},
		{"lease names", map[string]string{
			"RECORD_TOKEN_LEASE_MODE": "serve", "RECORD_TOKEN_LEASE_SECONDS": "1800",
			"RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT": "5", "RECORD_TOKEN_LEASE_MODE_SERVE_UID_SHA256S": "ab",
			"RECORD_TOKEN_LEASE_DEPLOYED_AT": "1",
		}, func(s RecordSettings) bool {
			return s.leases == pushdrecord.LeaseSettings{Mode: "serve", Seconds: "1800", ServePercent: "5", ServeUIDSHA256s: "ab", DeployedAt: "1"}
		}},
	} {
		got, err := ReadRecordSettings(env(with(tc.extra)))
		if err != nil || !tc.check(got) {
			t.Fatalf("%s: %+v, %v", tc.name, got, err)
		}
	}
	for _, missing := range []map[string]string{{"HOSTNAME": ""}, {"OMI_ENV_STAGE": ""}, {"OMI_ENV_STAGE": "local"}} {
		if _, err := ReadRecordSettings(env(with(missing))); err == nil {
			t.Fatalf("%v must refuse live custody", missing)
		}
	}
}
