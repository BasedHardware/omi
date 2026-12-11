package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// C1 and C2 bindings for the custody session (SCA-8621 PR #28156, SCA-8623 PR #28157).
// The session drives the windowBuffer and recordTokens contracts in register_custody.go;
// these are the production types behind them. They are built only when PUSHD_CUSTODY=live
// and both adapters exist; the wiring keeps the session dark until then, so none of this
// runs while pushd is at 0 replicas.

// Compile-time bindings: a signature drift in either slice fails the build here.
var (
	_ windowBuffer = (*pushd.WindowBuffer)(nil)
	_ recordTokens = c2Tokens{}
)

// newC1WindowBuffer opens one socket's C1 window buffer. The interface's constructor and
// pushd.NewWindowBuffer have the same arguments; the wrapper only narrows the return type.
func newC1WindowBuffer(sampleRate int, root string, timelineV2 bool) windowBuffer {
	return pushd.NewWindowBuffer(sampleRate, root, timelineV2)
}

// c2Tokens adapts the C2 pushdrecord store to the custody session's recordTokens port.
// The token transactions already match; only the lease and seal result types differ.
type c2Tokens struct {
	store pushdrecord.Store
}

func (t c2Tokens) Begin(ctx context.Context, uid, cid, token string) (bool, bool, error) {
	return t.store.Begin(ctx, uid, cid, token)
}

func (t c2Tokens) Renew(ctx context.Context, uid, cid, token string) (bool, error) {
	return t.store.Renew(ctx, uid, cid, token)
}

func (t c2Tokens) Clear(ctx context.Context, uid, cid, token string) error {
	return t.store.Clear(ctx, uid, cid, token)
}

func (t c2Tokens) Seal(ctx context.Context, uid, cid string) (sealOutcome, error) {
	outcome, err := t.store.Seal(ctx, uid, cid)
	return sealOutcome(outcome), err
}

func (t c2Tokens) MarkFailed(ctx context.Context, uid, cid string) error {
	return t.store.MarkFailed(ctx, uid, cid)
}

func (t c2Tokens) Abandon(ctx context.Context, uid, cid, token string) (bool, error) {
	return t.store.Abandon(ctx, uid, cid, token)
}

func (t c2Tokens) Lease(uid string) tokenLease {
	lease := t.store.Lease(uid)
	return tokenLease{
		Active:   lease.Active,
		Serving:  lease.Serving,
		Duration: time.Duration(lease.Seconds * float64(time.Second)),
	}
}
