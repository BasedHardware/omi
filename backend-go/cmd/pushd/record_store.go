package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Binds the C1 window buffer (internal/pushd WindowBuffer, SCA-8621) and the C2 producer
// token store (pushdrecord, SCA-8623) to the custody session's ports, reading C2's settings
// from the same environment Python's pusher reads.

// newC1Windows is C1's per-socket buffer behind the windowBuffer port.
func newC1Windows(sampleRate int, root string, timelineV2, framed bool) windowBuffer {
	if framed {
		return pushd.NewFramedWindowBuffer(root, clock.System{})
	}
	return pushd.NewWindowBuffer(sampleRate, root, timelineV2)
}

// recordStore is pushdrecord.Store behind the recordTokens port: its transactions as they
// are, with Seal's outcome and the lease converted to the session's types.
type recordStore struct{ pushdrecord.Store }

func (r recordStore) Seal(ctx context.Context, uid, cid string) (sealOutcome, pushdrecord.Projection, error) {
	outcome, published, err := r.Store.Seal(ctx, uid, cid)
	return sealOutcome(outcome), published, err
}

func (r recordStore) Lease(uid string) tokenLease {
	lease := r.Store.Lease(uid)
	return tokenLease{
		Active: lease.Active, Serving: lease.Serving,
		Duration: time.Duration(lease.Seconds * float64(time.Second)),
	}
}

type recordSettings = captureconfig.RecordSettings

func readRecordSettings(lookup lookupEnv) (recordSettings, error) {
	return captureconfig.ReadRecordSettings(lookup)
}

func openRecordStore(docs *docstore.Store, s recordSettings, readFile func(string) ([]byte, error), m *metrics) (recordTokens, error) {
	store, err := captureconfig.OpenRecordStore(docs, s, readFile, refuseRecovery(m))
	if err != nil {
		return nil, err
	}
	return recordStore{*store}, nil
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
