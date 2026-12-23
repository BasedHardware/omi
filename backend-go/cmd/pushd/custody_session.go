package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"log/slog"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// custodySession is one private-cloud socket's producer-token custody (custody C3, SCA-8598
// rev 2-5). It ports Python's PusherRecordBarrier (backend/utils/pusher_record_barrier.py)
// and the durable window path of receive_tasks (backend/routers/pusher.py) for production's
// configuration: durable outbox on, close v2 off, lease mode from the C2 port.
//
// Ownership: each socket mints, renews, clears or abandons only its own tokens, by exact
// token. A token is registered before the first byte of its conversation is buffered
// (row 1). An unknown storage outcome is never rerun: the socket latches, holds the token
// and closes 1011 (row 5). A token is abandoned only after every call of its socket has
// returned (row 9). A lost begin or clear response keeps the exact candidate so a later
// clear or abandon still names it (row 11).
//
// The receive loop drives it until the socket ends; then the drain registry owns it at
// process scope (drain_registry.go). Exactly one goroutine drives it at a time.
type custodySession struct {
	uid       string
	encrypted bool
	writer    custodian
	tokens    recordTokens
	debt      projectionDebt
	buffer    windowBuffer
	m         *metrics
	log       *slog.Logger
	now       func() time.Time
	newToken  func() string
	// ack sends opcode 203 for a committed window; nil unless listen asked audio_custody=1.
	ack func(context.Context, pushd.Receipt) error
	// closing reports that the socket has a terminal cause, so a held window stops waiting.
	closing func() bool

	conversation string
	// minted is upload_sessions: the outstanding token this socket minted per conversation.
	minted map[string]string
	// pendingClears are this socket's tokens whose exact clear has not yet succeeded.
	pendingClears map[tokenRef]struct{}
	checked       map[string]bool
	registered    map[string]bool
	failed        map[string]bool
	lateAppends   map[string]bool
	renewFailed   map[string]bool
	renewedAt     map[string]time.Time
	deleted       map[string]bool
	blocked       map[string]bool // retained without transcription, per conversation
	uploadFailed  bool

	// retained are cut windows not yet committed, oldest first (refused_windows).
	retained []pushd.SealedWindow
	// First permanently refused window. A transient hold may still commit at the tail.
	missingReason, missingMode string
	storedHead                 bool // re-verification failed for an already published regional receipt
	// owed are conversations with a committed window whose projection debt marker is not yet
	// written. A committed window owes its debt before its 203 is sent, so a peer that leaves
	// after the commit cannot drop it (pusher.py: "slot ownership precedes the ACK").
	owed map[string]bool
	// closeRequests are conversations whose producer release the drain owes, in order.
	closeRequests []string
	// unresolved latches an unknown storage outcome; fenced latches an owner that may no
	// longer receive custody. Both stop every later storage and token write.
	unresolved bool
	fenced     bool

	closeFailures   map[string]int
	retryAt         map[string]time.Time
	producerPending map[string]int
}

type tokenRef struct{ cid, token string }

// Python's bounds (pusher_record_barrier.py, pusher.py).
const (
	maxSocketRecordings     = 128
	producerPendingBudget   = 6
	closeRetryMax           = 60 * time.Second
	closeMetadataDeadline   = 30 * time.Second
	shadowRenewalRetry      = 300 * time.Second
	heldWindowRetryPause    = 50 * time.Millisecond
	maxCloseBackoffExponent = 6
)

var (
	// errCustodyUnresolved closes the socket 1011: a window's storage outcome is unknown.
	errCustodyUnresolved = errors.New("pushd custody: window commit outcome unknown")
	// errCustodyFenced closes the socket 1011: the owner's deletion fence refused a write.
	errCustodyFenced = errors.New("pushd custody: owner fence refused custody")
	// errCustodyAck closes the socket 1011: a committed window's 203 could not be sent.
	errCustodyAck = errors.New("pushd custody: opcode 203 undeliverable")
)

func newCustodySession(uid string, encrypted bool, p custodyPorts, buffer windowBuffer, m *metrics, log *slog.Logger) *custodySession {
	return &custodySession{
		uid: uid, encrypted: encrypted, writer: p.writer, tokens: p.tokens, debt: p.debt, buffer: buffer, m: m, log: log,
		now: time.Now, newToken: newCustodyToken, closing: func() bool { return false },
		minted: map[string]string{}, pendingClears: map[tokenRef]struct{}{}, checked: map[string]bool{},
		registered: map[string]bool{}, failed: map[string]bool{}, lateAppends: map[string]bool{},
		renewFailed: map[string]bool{}, renewedAt: map[string]time.Time{}, deleted: map[string]bool{}, blocked: map[string]bool{},
		closeFailures: map[string]int{}, retryAt: map[string]time.Time{}, producerPending: map[string]int{},
		owed: map[string]bool{},
	}
}

// newCustodyToken is uuid.uuid4().hex.
func newCustodyToken() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return hex.EncodeToString(b[:])
}

// newCustodyRoot is the socket's custody_root, a uuid4 hex like the token.
func newCustodyRoot() string { return newCustodyToken() }

// latched reports that no further storage or token write may start for this socket.
func (c *custodySession) latched() bool { return c.unresolved || c.fenced }

// audio buffers one accepted run: the conversation's token first, then the run, then any
// window the run closed is committed in order.
func (c *custodySession) audio(ctx context.Context, run pushd.CustodyRun) error {
	if c.latched() || (run.ConversationID != "" && (c.deleted[run.ConversationID] || c.blocked[run.ConversationID])) {
		return nil
	}
	if cid := run.ConversationID; cid != "" {
		c.begin(ctx, cid)
		c.renew(ctx, cid)
		if c.blocked[cid] {
			if len(run.PCM) > 0 {
				c.missing("other", "unknown")
			}
			return nil
		}
	}
	windows, err := c.buffer.Append(run)
	c.retained = append(c.retained, windows...)
	if err != nil {
		// append_window_run refused the run (stored_capture false), or a closed window failed
		// its seal: neither is custody, and nothing of it reaches the writer.
		c.refused(ctx, run.ConversationID)
	}
	if len(c.retained) == 0 {
		return nil
	}
	return c.flush(ctx, false)
}

// conversation applies a 103: the open window is cut and committed under the conversation
// being left, which then owes its producer release.
func (c *custodySession) switchConversation(ctx context.Context, sw pushd.ConversationSwitch) error {
	defer func() { c.conversation = sw.To }()
	if c.latched() || sw.From == sw.To || (sw.From == "" && c.buffer.Bytes() == 0) {
		return nil
	}
	if err := c.cut(ctx); err != nil {
		return err
	}
	if sw.From != "" {
		c.requestClose(sw.From)
	}
	return nil
}

// processClose applies an opcode-104 close notice before any reply is sent: the open window
// commits, then the conversation owes its producer release (pusher.py's 104 branch).
func (c *custodySession) processClose(ctx context.Context, cid string) error {
	if !c.latched() {
		if err := c.cut(ctx); err != nil {
			return err
		}
	}
	c.requestClose(cid)
	return nil
}

// tail is finish_receive's custody half: the last window commits once, never after an
// unknown outcome, and every window still retained holds its conversation's token.
func (c *custodySession) tail(ctx context.Context) {
	defer func() {
		if c.hasUnreceiptedAudio() {
			c.missing("other", "unknown")
		}
		if c.missingReason != "" {
			c.m.unreceiptedSessions.WithLabelValues(c.missingReason, c.missingMode).Inc()
		}
	}()
	if c.fenced {
		c.discard()
		return
	}
	if !c.unresolved {
		c.take(ctx)
		if err := c.flush(ctx, true); err != nil {
			c.log.Warn("pushd custody tail not committed", "error_type", errorType(err))
		}
	} else {
		c.markDebt(ctx) // flush marks when it runs; a skipped flush still owes the inline Mark
	}
	for _, w := range c.retained {
		if cid := w.Window().ConversationID; cid != "" {
			c.hold(cid)
		}
	}
	if c.conversation != "" {
		c.requestClose(c.conversation)
	}
}

func (c *custodySession) cut(ctx context.Context) error {
	c.take(ctx)
	return c.flush(ctx, false)
}

// take cuts the open window into retained. A window that fails its seal is refused under
// the conversation it was buffered for.
func (c *custodySession) take(ctx context.Context) {
	w, ok, err := c.buffer.Cut()
	switch {
	case err != nil:
		c.refused(ctx, c.conversation)
	case ok:
		c.retained = append(c.retained, w)
	}
}

func (c *custodySession) hasUnreceiptedAudio() bool {
	return c.buffer.Bytes() > 0 || len(c.retained) > 1 || (len(c.retained) == 1 && !c.storedHead)
}

func (c *custodySession) missing(reason, mode string) {
	if c.missingReason == "" {
		c.missingReason, c.missingMode = reason, mode
	}
}

// refused counts a run or window that is not custody and fails its conversation's
// recording, so its token is held for repair and never cleared by this socket. The failure
// marker is sticky, so it is written once per conversation: a window that fails its seal
// stays in the buffer, and every later run of that conversation is refused with it.
func (c *custodySession) refused(ctx context.Context, cid string) {
	c.missing("other", "unknown")
	c.m.custodyWindows.WithLabelValues("refused").Inc()
	if cid != "" && !c.failed[cid] && !c.blocked[cid] {
		c.fail(ctx, cid)
	}
}

func (c *custodySession) skipWindow(cid string) bool {
	if c.blocked[cid] {
		c.missing("other", "unknown")
		return true
	}
	if cid != "" && c.deleted[cid] {
		c.m.custodyWindows.WithLabelValues("deleted").Inc()
		return true
	}
	return false
}

// flush commits retained windows in order. A window whose lease renewal is refused while
// the lease serves stays retained: mid-session the receive loop waits for it, as Python
// stops intake on the first refusal; at the tail it is held.
func (c *custodySession) flush(ctx context.Context, tail bool) error {
	if c.ack == nil {
		defer c.markDebt(ctx)
	}
	for len(c.retained) > 0 && !c.latched() {
		sealed := c.retained[0]
		w := sealed.Window()
		if c.skipWindow(w.ConversationID) {
			c.retained = c.retained[1:]
			continue
		}
		if w.ConversationID != "" && !c.renew(ctx, w.ConversationID) {
			if c.blocked[w.ConversationID] {
				continue
			}
			if tail || c.closing() {
				return nil
			}
			select {
			case <-ctx.Done():
				return ctx.Err()
			case <-time.After(heldWindowRetryPause):
			}
			continue
		}
		if err := c.commit(ctx, sealed); err != nil {
			return err
		}
	}
	return nil
}

// commit writes one window. Success acknowledges it; a tombstoned conversation drops it and
// its later windows; an owner fence refusal latches fenced; anything else is an unknown
// outcome: latched, never rerun, its token held.
func (c *custodySession) commit(ctx context.Context, sealed pushd.SealedWindow) error {
	w := sealed.Window()
	receipt, err := c.writer.Commit(ctx, c.uid, c.encrypted, sealed)
	if err != nil {
		c.observeCommitFailure(err)
	}
	switch {
	case err == nil:
		c.retained = c.retained[1:]
		c.m.custodyWindows.WithLabelValues("committed").Inc()
		if w.ConversationID != "" {
			c.owed[w.ConversationID] = true
		}
		if c.lateAppends[w.ConversationID] {
			delete(c.lateAppends, w.ConversationID)
			c.m.custodyTokens.WithLabelValues("late_append", "ok").Inc()
		}
		return c.ackCommitted(ctx, w.ConversationID, receipt)
	case errors.Is(err, pushdcustody.ErrDeleted), errors.Is(err, pushdowner.ErrConversationDeleted):
		c.retained = c.retained[1:]
		c.storedHead = false
		c.deleted[w.ConversationID] = true
		delete(c.owed, w.ConversationID) // a tombstoned conversation is not projected
		c.m.custodyWindows.WithLabelValues("deleted").Inc()
		return nil
	case errors.Is(err, docstore.ErrOwnerDeleting), errors.Is(err, pushdowner.ErrDestructiveOperation):
		c.fenced = true
		c.discard()
		c.m.custodyWindows.WithLabelValues("fenced").Inc()
		return errCustodyFenced
	default:
		c.unresolved = true
		if w.ConversationID != "" {
			c.hold(w.ConversationID)
		}
		c.m.custodyWindows.WithLabelValues("unresolved").Inc()
		c.log.Warn("pushd custody commit outcome unknown", "error_type", errorType(err))
		return errCustodyUnresolved
	}
}

func (c *custodySession) observeCommitFailure(err error) {
	reason, mode := "write_error", "unknown"
	if failure, ok := errors.AsType[*pushdcustody.CommitError](err); ok {
		if failure.Stored {
			c.storedHead = true
			return
		}
		mode = "private"
		if failure.Regional {
			mode = "regional"
		}
		if failure.Overlap {
			reason = "overlap"
		}
	}
	if errors.Is(err, pushdcustody.ErrDeleted) || errors.Is(err, pushdowner.ErrConversationDeleted) ||
		errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, pushdowner.ErrDestructiveOperation) {
		reason = "deletion_gate"
	}
	c.missing(reason, mode)
}

// ackCommitted persists linked audio's marker before sending 203. Both the
// CronJob and playback-on-demand discover work by marker.
func (c *custodySession) ackCommitted(ctx context.Context, cid string, receipt pushd.Receipt) error {
	if c.ack == nil {
		return nil
	}
	if cid != "" {
		c.markDebt(ctx)
		if c.fenced {
			return errCustodyFenced
		}
		if c.owed[cid] {
			c.requestClose(cid)
			return errCustodyAck
		}
	}
	return c.ack(ctx, receipt)
}

// discard drops every retained and open window of a fenced socket and releases its bytes.
// Its tokens stay as they are: the deletion executor removes the rows.
func (c *custodySession) discard() {
	if c.hasUnreceiptedAudio() {
		c.missing("deletion_gate", "unknown")
	}
	c.retained = nil
	clear(c.owed)
	if _, _, err := c.buffer.Cut(); err != nil {
		// The open window is dropped either way: a fenced socket stores nothing.
		c.log.Debug("pushd custody fenced window not sealed", "error_type", errorType(err))
	}
}

// markDebt persists outstanding projection debt before a 203, or once per flush
// without ACKs. Failed markers remain owed for the drain. A fenced socket
// writes nothing because the deletion executor owns its rows.
func (c *custodySession) markDebt(ctx context.Context) {
	if c.fenced || len(c.owed) == 0 {
		return
	}
	cids := slices.Sorted(maps.Keys(c.owed))
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	err := c.debt.Mark(call, c.uid, cids)
	cancel()
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		// The owner is being deleted: like a fenced commit, nothing more is written and the
		// deletion executor owns the rows. Python's mark_many has no fence and would write.
		c.fenced = true
		c.discard()
		c.m.custodyDebt.WithLabelValues("fenced").Inc()
		return
	}
	if err != nil {
		c.m.custodyDebt.WithLabelValues("error").Inc()
		c.log.Warn("pushd custody projection debt not marked", "error_type", errorType(err))
		return
	}
	c.m.custodyDebt.WithLabelValues("marked").Add(float64(len(cids)))
	clear(c.owed)
}

// stopRetained retires only local obligations. The stored token belongs to
// the retained capture and must not be cleared, failed or abandoned.
func (c *custodySession) stopRetained(cid string, err error) bool {
	if !errors.Is(err, pushdrecord.ErrRetained) {
		return false
	}
	c.blocked[cid] = true
	delete(c.owed, cid)
	delete(c.minted, cid)
	for ref := range c.pendingClears {
		if ref.cid == cid {
			delete(c.pendingClears, ref)
		}
	}
	c.forgetLease(cid)
	c.retire(cid)
	return true
}

// begin is begin_recording: the exact candidate is kept before dispatch, so a lost response
// still leaves it to be cleared or abandoned (row 11).
func (c *custodySession) begin(ctx context.Context, cid string) {
	if c.checked[cid] || c.failed[cid] || c.blocked[cid] {
		return
	}
	if c.uploadFailed || len(c.checked)+len(c.pendingClears)+len(c.blocked) >= maxSocketRecordings {
		c.m.custodyTokens.WithLabelValues("begin", "capacity").Inc()
		c.fail(ctx, cid)
		return
	}
	c.checked[cid] = true
	token := c.newToken()
	c.minted[cid] = token
	began := c.now()
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	registered, late, err := c.tokens.Begin(call, c.uid, cid, token)
	cancel()
	if c.stopRetained(cid, err) {
		c.m.custodyTokens.WithLabelValues("begin", "refused").Inc()
		return
	}
	if err != nil {
		c.m.custodyTokens.WithLabelValues("begin", "error").Inc()
		c.fail(ctx, cid)
		return
	}
	if !registered {
		// As Python: a refused registration forgets the token but still commits the audio
		// (pusher_record_barrier.py:348-349, then pusher.py:2073,2080 append the run anyway).
		delete(c.minted, cid)
		c.m.custodyTokens.WithLabelValues("begin", "refused").Inc()
		return
	}
	c.m.custodyTokens.WithLabelValues("begin", "ok").Inc()
	if c.failed[cid] {
		return
	}
	c.registered[cid] = true
	if late {
		c.lateAppends[cid] = true
	}
	if c.tokens.Lease(c.uid).Active {
		// A delayed commit response must not make an old lease look newly renewed.
		c.renewedAt[cid] = began
	}
}

// renew is renew_recording: on frame-bearing batches only, at most every half lease. A
// failure holds the window only while the lease serves for this uid.
func (c *custodySession) renew(ctx context.Context, cid string) bool {
	lease := c.tokens.Lease(c.uid)
	if !lease.Active || c.minted[cid] == "" || c.failed[cid] || !c.registered[cid] {
		return !c.renewFailed[cid]
	}
	now := c.now()
	if last, ok := c.renewedAt[cid]; ok && now.Sub(last) < lease.Duration/2 {
		return !c.renewFailed[cid]
	}
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	late, err := c.tokens.Renew(call, c.uid, cid, c.minted[cid])
	cancel()
	if c.stopRetained(cid, err) {
		return false
	}
	if err != nil {
		if !lease.Serving {
			// Observation only: back off briefly instead of a full half lease.
			half := lease.Duration / 2
			c.renewedAt[cid] = c.now().Add(-half + min(shadowRenewalRetry, half))
			c.m.custodyTokens.WithLabelValues("renew", "error_shadow").Inc()
			return !c.renewFailed[cid]
		}
		c.renewFailed[cid] = true
		c.m.custodyTokens.WithLabelValues("renew", "error").Inc()
		return false
	}
	c.m.custodyTokens.WithLabelValues("renew", "ok").Inc()
	if !c.registered[cid] || c.failed[cid] {
		return !lease.Serving && !c.renewFailed[cid]
	}
	if late {
		c.lateAppends[cid] = true
	}
	c.renewedAt[cid] = now
	delete(c.renewFailed, cid)
	return true
}
