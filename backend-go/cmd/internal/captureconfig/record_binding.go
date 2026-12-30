// Package captureconfig reads recording settings shared by apid and pushd.
package captureconfig

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type lookupEnv = func(string) (string, bool)

// RecordSettings is what pushdrecord needs from the environment, read with the custody
// config at startup.
type RecordSettings struct {
	pod    string
	leases pushdrecord.LeaseSettings
	config pushdrecord.Config
}

// ReadLeases reads the lease cohort without requiring a producer identity.
func ReadLeases(lookup lookupEnv) RecordSettings {
	get := func(key string) string { v, _ := lookup(key); return strings.TrimSpace(v) }
	return RecordSettings{
		leases: pushdrecord.LeaseSettings{
			Mode: get("RECORD_TOKEN_LEASE_MODE"), Seconds: get("RECORD_TOKEN_LEASE_SECONDS"),
			ServePercent:    get("RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT"),
			ServeUIDSHA256s: get("RECORD_TOKEN_LEASE_MODE_SERVE_UID_SHA256S"),
			DeployedAt:      get("RECORD_TOKEN_LEASE_DEPLOYED_AT"),
		},
	}
}

// Serving applies the producer's exact per-owner selection.
func (s RecordSettings) Serving(uid string) bool {
	return (pushdrecord.Store{Leases: s.leases}).Lease(uid).Serving
}

// ReadRecordSettings reads Python's names: the token lease (record_seal_rules,
// refactor_modes), the seal refusal stamp and native wake switches, the pipeline ledger
// TTL, and OMI_ENV_STAGE for the batch job namespace.
func ReadRecordSettings(lookup lookupEnv) (RecordSettings, error) {
	get := func(key string) string { v, _ := lookup(key); return strings.TrimSpace(v) }
	raw, _ := lookup("RECORD_REPAIR_HOLD_MANIFEST_JSON")
	held, err := pushdrecord.ParseRepairMembership(get("RECORD_REPAIR_HOLD_REVISION"), raw)
	if err != nil {
		return RecordSettings{}, err
	}
	s := RecordSettings{
		pod:    get("HOSTNAME"),
		leases: ReadLeases(lookup).leases,
		config: pushdrecord.Config{
			Held:            held,
			RecordingShadow: DefaultOn(get("GO_RECORDING_SHADOW")),
			WorkerSeal:      DefaultOn(get("GO_RECORD_SEAL")),
			Stage:           strings.ToLower(get("OMI_ENV_STAGE")),
			RefusedStamp:    refusedStamp(lookup),
			NativeWake:      DefaultOn(get("PUSHER_RECORD_SEAL_WAKE_ENABLED")),
		},
	}
	if s.pod == "" {
		return RecordSettings{}, errors.New("PUSHD_CUSTODY=live needs HOSTNAME: it is the producer token's pod")
	}
	switch s.config.Stage {
	case "prod", "dev":
	default:
		return RecordSettings{}, errors.New("PUSHD_CUSTODY=live needs OMI_ENV_STAGE=prod or dev: it names the batch job namespace")
	}
	if DefaultOn(get("PIPELINE_LEDGER")) {
		s.config.LedgerTTL = ledgerTTL(get("PIPELINE_LEDGER_TERMINAL_TTL_SECONDS"))
	}
	return s, nil
}

// refusedStamp is record_seal_rules.refused_stamp_enabled: os.getenv(name, 'true') == 'true'
// after strip and lower, so only an unset variable defaults on.
func refusedStamp(lookup lookupEnv) bool {
	raw, ok := lookup("RECORD_SEAL_REFUSED_STAMP_ENABLED")
	return !ok || strings.ToLower(strings.TrimSpace(raw)) == "true"
}

// DefaultOn is refactor_modes.default_on: on unless a false word.
func DefaultOn(raw string) bool {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "0", "false", "off", "no":
		return false
	}
	return true
}

// ledgerTTL is pipeline_ledger.terminal_ttl_seconds: 26 h by default, clamped to [26 h, 7 d].
func ledgerTTL(raw string) time.Duration {
	const floor, ceiling = 93600, 7 * 86400
	seconds := floor
	if raw != "" {
		n, err := strconv.Atoi(raw)
		if err == nil {
			seconds = n
		}
	}
	return time.Duration(max(floor, min(ceiling, seconds))) * time.Second
}

// OpenRecordStore builds the C2 store on the custody Firestore store, with the producer
// identity read once from /proc as Python's producer_identity does. A missing /proc refuses
// live custody: a token without a process start can never be proven dead.
func OpenRecordStore(docs *docstore.Store, s RecordSettings, readFile func(string) ([]byte, error), refuse func(string, bool) map[string]any) (*pushdrecord.Store, error) {
	system, err := readFile("/proc/stat")
	if err != nil {
		return nil, fmt.Errorf("pushd custody producer identity: %w", err)
	}
	self, err := readFile("/proc/self/stat")
	if err != nil {
		return nil, fmt.Errorf("pushd custody producer identity: %w", err)
	}
	producer, err := pushdrecord.LinuxProducer(s.pod, string(system), string(self))
	if err != nil {
		return nil, err
	}
	config := s.config
	config.RecoveryPolicy = refuse
	return &pushdrecord.Store{
		Docs: docs, Clock: clock.System{}, Producer: producer, Leases: s.leases, Config: config,
	}, nil
}
