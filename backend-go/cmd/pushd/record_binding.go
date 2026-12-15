package main

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Binds the C1 window buffer (internal/pushd WindowBuffer, SCA-8621) and the C2 producer
// token store (pushdrecord, SCA-8623) to the custody session's ports, reading C2's settings
// from the same environment Python's pusher reads.

// newC1Windows is C1's per-socket buffer behind the windowBuffer port.
func newC1Windows(sampleRate int, root string, timelineV2 bool) windowBuffer {
	return sealingWindows{pushd.NewWindowBuffer(sampleRate, root, timelineV2)}
}

// sealingWindows seals each window C1's buffer closes. It exists until lane L1 makes
// pushd.WindowBuffer return sealed windows itself; newC1Windows then returns the buffer.
type sealingWindows struct{ *pushd.WindowBuffer }

func (s sealingWindows) Append(run pushd.CustodyRun) ([]pushd.SealedWindow, error) {
	windows, err := s.WindowBuffer.Append(run)
	sealed := make([]pushd.SealedWindow, 0, len(windows))
	for _, w := range windows {
		one, sealErr := pushd.Seal(w)
		if sealErr != nil {
			return sealed, sealErr
		}
		sealed = append(sealed, one)
	}
	return sealed, err
}

func (s sealingWindows) Cut() (pushd.SealedWindow, bool, error) {
	w, ok := s.WindowBuffer.Cut()
	if !ok {
		return pushd.SealedWindow{}, false, nil
	}
	sealed, err := pushd.Seal(w)
	return sealed, err == nil, err
}

// recordStore is pushdrecord.Store behind the recordTokens port: its transactions as they
// are, with Seal's outcome and the lease converted to the session's types.
type recordStore struct{ pushdrecord.Store }

func (r recordStore) Seal(ctx context.Context, uid, cid string) (sealOutcome, error) {
	outcome, err := r.Store.Seal(ctx, uid, cid)
	return sealOutcome(outcome), err
}

func (r recordStore) Lease(uid string) tokenLease {
	lease := r.Store.Lease(uid)
	return tokenLease{
		Active: lease.Active, Serving: lease.Serving,
		Duration: time.Duration(lease.Seconds * float64(time.Second)),
	}
}

// recordSettings is what pushdrecord needs from the environment, read with the custody
// config at startup.
type recordSettings struct {
	pod    string
	leases pushdrecord.LeaseSettings
	config pushdrecord.Config
}

// readRecordSettings reads Python's names: the token lease (record_seal_rules,
// refactor_modes), the seal refusal stamp and native wake switches, the pipeline ledger
// TTL, and OMI_ENV_STAGE for the batch job namespace.
func readRecordSettings(lookup lookupEnv) (recordSettings, error) {
	get := func(key string) string { v, _ := lookup(key); return strings.TrimSpace(v) }
	s := recordSettings{
		pod: get("HOSTNAME"),
		leases: pushdrecord.LeaseSettings{
			Mode: get("RECORD_TOKEN_LEASE_MODE"), Seconds: get("RECORD_TOKEN_LEASE_SECONDS"),
			ServePercent:    get("RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT"),
			ServeUIDSHA256s: get("RECORD_TOKEN_LEASE_MODE_SERVE_UID_SHA256S"),
			DeployedAt:      get("RECORD_TOKEN_LEASE_DEPLOYED_AT"),
		},
		config: pushdrecord.Config{
			Stage:        strings.ToLower(get("OMI_ENV_STAGE")),
			RefusedStamp: refusedStamp(lookup),
			NativeWake:   defaultOn(get("PUSHER_RECORD_SEAL_WAKE_ENABLED")),
		},
	}
	if s.pod == "" {
		return recordSettings{}, errors.New("PUSHD_CUSTODY=live needs HOSTNAME: it is the producer token's pod")
	}
	switch s.config.Stage {
	case "prod", "dev":
	default:
		return recordSettings{}, errors.New("PUSHD_CUSTODY=live needs OMI_ENV_STAGE=prod or dev: it names the batch job namespace")
	}
	if defaultOn(get("PIPELINE_LEDGER")) {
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

// defaultOn is refactor_modes.default_on: on unless a false word.
func defaultOn(raw string) bool {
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

// openRecordStore builds the C2 store on the custody Firestore store, with the producer
// identity read once from /proc as Python's producer_identity does. A missing /proc refuses
// live custody: a token without a process start can never be proven dead.
func openRecordStore(docs *docstore.Store, s recordSettings, readFile func(string) ([]byte, error), m *metrics) (recordTokens, error) {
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
	config.RecoveryPolicy = refuseRecovery(m)
	return recordStore{pushdrecord.Store{
		Docs: docs, Clock: clock.System{}, Producer: producer, Leases: s.leases, Config: config,
	}}, nil
}

// refuseRecovery is the recovery policy for a late frame on a pre-policy reservation (D4):
// Python's admission_fallback (resolve_batch_policy) has no Go port, so it refuses. It
// counts the refusal and returns no policy, and pushdrecord then fails the token
// transaction with ErrSchema before any write; the socket marks that recording failed and
// holds its token for repair. A non-zero count halts ramp advancement.
func refuseRecovery(m *metrics) func(uid string, pending bool) map[string]any {
	return func(string, bool) map[string]any {
		m.custodyRecoveryRefused.Inc()
		return nil
	}
}
