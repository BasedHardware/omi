package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The custody session drives four ports: the contract the SCA-8610 lanes build against
// (KB projects/backend-target-architecture/pushd-custody-session-2026-12-15.md, section 2).
// openCustody (custody.go) wires all four:
//
//   - writer (custodian, custody.go): pushdcustody behind the pushdowner fence. Lane L1
//     makes it take a pushd.SealedWindow.
//   - windows (windowBuffer): pushd.WindowBuffer. Lane L1 makes it return sealed windows.
//   - tokens (recordTokens): pushdrecord.Store through record_binding.go's wrapper,
//     which converts pushdrecord.SealOutcome and the lease to the session's types; lane L2
//     (PR #28155).
//   - debt (projectionDebt): the record_projection_rebuild_jobs marker, lane L3.
//
// Each method names the Python function whose transaction or boundary it must reproduce.

// windowBuffer is one socket's durable private-cloud window: pusher.py's
// private_cloud_sync_buffer, durable_window_frames, custody_root and custody_sequence. It is
// called only from the socket's receive loop. The custody session decides when a window is
// cut for a conversation switch (103), a process close (104) or the tail; the buffer owns
// every other boundary and the window's frame checkpoints, sequence and source root. Every
// window it hands back is sealed, so a window whose frames do not match its PCM never
// reaches the writer.
type windowBuffer interface {
	Conflicts(pushd.Audio, int) bool
	// Append buffers one accepted run and returns, in order, the windows it closed: a v2
	// discontinuity (run.Discontinuity) cuts the open window before the run, and 60 s of
	// PCM (sample_rate*2*60 bytes) cuts it after. The run's PCM may be retained.
	Append(run pushd.CustodyRun) ([]pushd.SealedWindow, error)
	// Cut closes the open window, if it holds any PCM.
	Cut() (pushd.SealedWindow, bool, error)
	// Bytes is the PCM the open window holds, for the per-socket memory bound.
	Bytes() int
}

// newWindowBuffer opens one socket's buffer. root is the socket's custody_root (uuid4 hex),
// fixed for the socket's life so source names never collide across sockets or engines.
type newWindowBuffer func(sampleRate int, root string, timelineV2, framed bool) windowBuffer

// sealOutcome is seal_record_audio's result: "" sealed, else its refusal reason. The set is
// Python's: producer_pending, upload_failed, deleted, not_batch_owner and the others it
// returns are all terminal for this socket except producer_pending.
type sealOutcome string

const (
	sealDone            sealOutcome = ""
	sealProducerPending sealOutcome = "producer_pending"
)

// tokenLease is the record token lease as Python's record_seal_rules reads it for one uid.
type tokenLease struct {
	// Active is RECORD_TOKEN_LEASE_MODE != "off". With the lease off (production as read
	// 2026-12-11T00:31:42Z) no renewal is attempted and no wall-clock path releases a token.
	Active bool
	// Serving is token_lease_serving(uid): a failed renewal holds the window only then.
	Serving bool
	// Duration is token_lease_seconds(); renewal is attempted at most every Duration/2.
	Duration time.Duration
}

// recordTokens is tokenTransitions plus the token lease for uid: pushdrecord.Store through
// record_binding.go's recordStore.
type recordTokens interface {
	tokenTransitions
	WaitForProjection(context.Context, string, string, float64) (bool, error)
	Lease(uid string) tokenLease
}

// tokenTransitions are the producer-token transactions on users/{uid}/conversations/{cid}:
// Python's record_audio transactions, with pushd's producer identity {pod,
// process_started_at, producer_engine: "pushd"} and the record_pushd_tokens_held inventory
// marker written in the same transaction as every record_upload_sessions mutation. Tokens
// are exact: each call names the one token this socket minted and touches no other.
type tokenTransitions interface {
	// Begin is set_record_upload_pending(uid, cid, token, True, producer=...). registered is
	// false when the row is gone (never recreated) or a legacy lane owns it. late is the
	// transaction's late-append observation (lease active only). Idempotent per token: a
	// retry after a lost response returns the original observation (custody row 11).
	Begin(ctx context.Context, uid, cid, token string) (registered, late bool, err error)
	// Renew is renew_record_token_lease(source='frames', session=token); late as above.
	Renew(ctx context.Context, uid, cid, token string) (late bool, err error)
	// Clear is set_record_upload_pending(uid, cid, token, False): removes exactly token.
	Clear(ctx context.Context, uid, cid, token string) error
	// Seal is seal_record_audio(uid, cid).
	Seal(ctx context.Context, uid, cid string) (sealOutcome, pushdrecord.Projection, error)
	// MarkFailed is mark_record_upload_failed(uid, cid): sticky; repair takes over.
	MarkFailed(ctx context.Context, uid, cid string) error
	// Abandon is abandon_record_upload_session(uid, cid, token): stamps abandoned_at on
	// exactly token. The custody session calls it only after every I/O of the socket that
	// minted token has returned (custody row 9). It reports whether a token was stamped.
	Abandon(ctx context.Context, uid, cid, token string) (bool, error)
}

// projectionDebt is pusher_audio_projection.defer_close_refresh's durable half without the
// in-process playback coordinator: record_projection_rebuild.mark_many(uid, cids) after a
// committed window. One idempotent marker per (uid, cid) at
// record_projection_rebuild_jobs/{sha256(json([uid, cid]))}, at most 256 cids per call; the
// rebuild CronJob projects audio_files from the raw custody objects. Mark always rewrites
// the marker (a set, so its update_time advances): a rebuild retires only the version it
// observed (retire_observed), so debt marked during a rebuild survives it.
type projectionDebt interface {
	Mark(ctx context.Context, uid string, cids []string) error
}

// custodyPorts are what live custody needs. A nil port means its lane has not landed: such
// a binary never builds a custody session, and serve stays refused.
type custodyPorts struct {
	writer  custodian
	windows newWindowBuffer
	tokens  recordTokens
	debt    projectionDebt
}

func (p custodyPorts) complete() bool {
	return p.writer != nil && p.windows != nil && p.tokens != nil && p.debt != nil
}
