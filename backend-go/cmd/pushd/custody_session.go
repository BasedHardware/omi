package main

import (
	"context"
	crypto "crypto/rand"
	"encoding/hex"
	"errors"
	"log/slog"
	"math/rand/v2"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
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
	uploadFailed  bool

	// retained are cut windows not yet committed, oldest first (refused_windows).
	retained []pushd.Window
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
		uid: uid, encrypted: encrypted, writer: p.writer, tokens: p.tokens, buffer: buffer, m: m, log: log,
		now: time.Now, newToken: newCustodyToken, closing: func() bool { return false },
		minted: map[string]string{}, pendingClears: map[tokenRef]struct{}{}, checked: map[string]bool{},
		registered: map[string]bool{}, failed: map[string]bool{}, lateAppends: map[string]bool{},
		renewFailed: map[string]bool{}, renewedAt: map[string]time.Time{}, deleted: map[string]bool{},
		closeFailures: map[string]int{}, retryAt: map[string]time.Time{}, producerPending: map[string]int{},
	}
}

// newCustodyToken is uuid.uuid4().hex.
func newCustodyToken() string {
	var b [16]byte
	_, _ = crypto.Read(b[:])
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
	if c.latched() || (run.ConversationID != "" && c.deleted[run.ConversationID]) {
		return nil
	}
	if cid := run.ConversationID; cid != "" {
		c.begin(ctx, cid)
		c.renew(ctx, cid)
	}
	windows, err := c.buffer.Append(run)
	if err != nil {
		// append_window_run refused the run (stored_capture false): it is not custody.
		c.m.custodyWindows.WithLabelValues("refused").Inc()
		if run.ConversationID != "" {
			c.fail(ctx, run.ConversationID)
		}
		return nil
	}
	if len(windows) == 0 {
		return nil
	}
	c.retained = append(c.retained, windows...)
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
	if c.fenced {
		c.discard()
		return
	}
	if !c.unresolved {
		if w, ok := c.buffer.Cut(); ok {
			c.retained = append(c.retained, w)
		}
		if err := c.flush(ctx, true); err != nil {
			c.log.Warn("pushd custody tail not committed", "error_type", errorType(err))
		}
	}
	for _, w := range c.retained {
		if w.ConversationID != "" {
			c.hold(w.ConversationID)
		}
	}
	if c.conversation != "" {
		c.requestClose(c.conversation)
	}
}

func (c *custodySession) cut(ctx context.Context) error {
	if w, ok := c.buffer.Cut(); ok {
		c.retained = append(c.retained, w)
	}
	return c.flush(ctx, false)
}

// flush commits retained windows in order. A window whose lease renewal is refused while
// the lease serves stays retained: mid-session the receive loop waits for it, as Python
// stops intake on the first refusal; at the tail it is held.
func (c *custodySession) flush(ctx context.Context, tail bool) error {
	for len(c.retained) > 0 && !c.latched() {
		w := c.retained[0]
		if c.deleted[w.ConversationID] && w.ConversationID != "" {
			c.retained = c.retained[1:]
			c.m.custodyWindows.WithLabelValues("deleted").Inc()
			continue
		}
		if w.ConversationID != "" && !c.renew(ctx, w.ConversationID) {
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
		if err := c.commit(ctx, w); err != nil {
			return err
		}
	}
	return nil
}

// commit writes one window. Success acknowledges it; a tombstoned conversation drops it and
// its later windows; an owner fence refusal latches fenced; anything else is an unknown
// outcome: latched, never rerun, its token held.
func (c *custodySession) commit(ctx context.Context, w pushd.Window) error {
	receipt, err := c.writer.Commit(ctx, c.uid, c.encrypted, w)
	switch {
	case err == nil:
		c.retained = c.retained[1:]
		c.m.custodyWindows.WithLabelValues("committed").Inc()
		if c.lateAppends[w.ConversationID] {
			delete(c.lateAppends, w.ConversationID)
			c.m.custodyTokens.WithLabelValues("late_append", "ok").Inc()
		}
		if c.ack != nil {
			if ackErr := c.ack(ctx, receipt); ackErr != nil {
				return ackErr
			}
		}
		return nil
	case errors.Is(err, pushdcustody.ErrDeleted), errors.Is(err, pushdowner.ErrConversationDeleted):
		c.retained = c.retained[1:]
		c.deleted[w.ConversationID] = true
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

// discard drops every retained and open window of a fenced socket and releases its bytes.
// Its tokens stay as they are: the deletion executor removes the rows.
func (c *custodySession) discard() {
	c.retained = nil
	c.buffer.Cut()
}

// begin is begin_recording: the exact candidate is kept before dispatch, so a lost response
// still leaves it to be cleared or abandoned (row 11).
func (c *custodySession) begin(ctx context.Context, cid string) {
	if c.checked[cid] || c.failed[cid] {
		return
	}
	if c.uploadFailed || len(c.checked)+len(c.pendingClears) >= maxSocketRecordings {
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
	if err != nil {
		c.m.custodyTokens.WithLabelValues("begin", "error").Inc()
		c.fail(ctx, cid)
		return
	}
	if !registered {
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
	if last, ok := c.renewedAt[cid]; ok && now.Sub(last) < lease.Seconds/2 {
		return !c.renewFailed[cid]
	}
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	late, err := c.tokens.Renew(call, c.uid, cid, c.minted[cid])
	cancel()
	if err != nil {
		if !lease.Serving {
			// Observation only: back off briefly instead of a full half lease.
			half := lease.Seconds / 2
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

// hold is hold_recording: the token is kept and the conversation is never cleared by this
// socket; repair releases it on proof.
func (c *custodySession) hold(cid string) {
	if len(c.failed) < maxSocketRecordings {
		c.failed[cid] = true
	} else {
		c.uploadFailed = true
	}
}

// fail is fail_recording: hold, forget the lease, and record the sticky failure marker.
func (c *custodySession) fail(ctx context.Context, cid string) {
	c.hold(cid)
	c.forgetLease(cid)
	if c.latched() {
		return
	}
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	defer cancel()
	if err := c.tokens.MarkFailed(call, c.uid, cid); err != nil {
		c.m.custodyTokens.WithLabelValues("mark_failed", "error").Inc()
		return
	}
	c.m.custodyTokens.WithLabelValues("mark_failed", "ok").Inc()
}

func (c *custodySession) forgetLease(cid string) {
	delete(c.registered, cid)
	delete(c.renewFailed, cid)
	delete(c.lateAppends, cid)
	delete(c.renewedAt, cid)
}

func (c *custodySession) requestClose(cid string) {
	for _, pending := range c.closeRequests {
		if pending == cid {
			return
		}
	}
	if len(c.closeRequests) < maxSocketRecordings {
		c.closeRequests = append(c.closeRequests, cid)
	}
}

// drain releases every requested conversation at process scope: exact-token clear, then
// seal, retried with backoff while the process lives (keep_close_pending). It returns when
// every request settled or ctx ends.
func (c *custodySession) drain(ctx context.Context) {
	for len(c.closeRequests) > 0 {
		var remaining []string
		next := time.Time{}
		for _, cid := range c.closeRequests {
			if ctx.Err() != nil {
				return
			}
			if c.finish(ctx, cid) {
				continue
			}
			remaining = append(remaining, cid)
			if at := c.retryAt[cid]; next.IsZero() || at.Before(next) {
				next = at
			}
		}
		c.closeRequests = remaining
		if len(remaining) == 0 {
			return
		}
		wait := max(next.Sub(c.now()), 0)
		select {
		case <-ctx.Done():
			return
		case <-time.After(wait):
		}
	}
}

// finish is finish_recording for a retained drain. It reports whether the conversation is
// settled locally: released and sealed, refused terminally, or held for repair.
func (c *custodySession) finish(ctx context.Context, cid string) bool {
	if c.fenced || c.uploadFailed || c.failed[cid] {
		c.retire(cid)
		return true // A held tail is not a successful drain.
	}
	if c.now().Before(c.retryAt[cid]) {
		return false
	}
	if token, ok := c.minted[cid]; ok {
		c.pendingClears[tokenRef{cid, token}] = struct{}{}
	}
	delete(c.checked, cid)
	for ref := range c.pendingClears {
		if ref.cid != cid {
			continue
		}
		call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
		err := c.tokens.Clear(call, c.uid, cid, ref.token)
		cancel()
		if err != nil {
			c.m.custodyTokens.WithLabelValues("clear", "error").Inc()
			return c.retry(cid)
		}
		c.m.custodyTokens.WithLabelValues("clear", "ok").Inc()
		delete(c.pendingClears, ref)
		if c.minted[cid] == ref.token {
			delete(c.minted, cid)
			c.forgetLease(cid)
		}
	}
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	outcome, err := c.tokens.Seal(call, c.uid, cid)
	cancel()
	if err != nil {
		c.m.custodyTokens.WithLabelValues("seal", "error").Inc()
		return c.retry(cid)
	}
	c.m.custodySeals.WithLabelValues(sealLabel(outcome)).Inc()
	if outcome == sealProducerPending {
		// Another producer still owes audio. A retained drain does not wait forever on it.
		attempts := min(c.producerPending[cid]+1, producerPendingBudget)
		c.producerPending[cid] = attempts
		if attempts >= producerPendingBudget && c.minted[cid] == "" && !c.hasPendingClear(cid) {
			c.retire(cid)
			return true // Local scheduling completion, never a successful seal.
		}
		return c.retry(cid)
	}
	c.retire(cid)
	return true
}

func (c *custodySession) hasPendingClear(cid string) bool {
	for ref := range c.pendingClears {
		if ref.cid == cid {
			return true
		}
	}
	return false
}

// retry schedules the next attempt with jittered exponential backoff up to closeRetryMax.
func (c *custodySession) retry(cid string) bool {
	attempts := min(c.closeFailures[cid]+1, maxCloseBackoffExponent)
	c.closeFailures[cid] = attempts
	ceiling := min(time.Duration(1<<attempts)*time.Second, closeRetryMax)
	c.retryAt[cid] = c.now().Add(ceiling/2 + rand.N(ceiling/2+1))
	return false
}

func (c *custodySession) retire(cid string) {
	delete(c.closeFailures, cid)
	delete(c.retryAt, cid)
	delete(c.producerPending, cid)
	delete(c.checked, cid)
}

// outstanding is every token this socket minted and has not cleared.
func (c *custodySession) outstanding() []tokenRef {
	seen := map[tokenRef]struct{}{}
	var refs []tokenRef
	for cid, token := range c.minted {
		ref := tokenRef{cid, token}
		seen[ref] = struct{}{}
		refs = append(refs, ref)
	}
	for ref := range c.pendingClears {
		if _, ok := seen[ref]; !ok {
			refs = append(refs, ref)
		}
	}
	return refs
}

// abandon is abandon_recordings: it stamps abandoned_at on each outstanding token of this
// socket. The caller guarantees every call of the socket has returned. Each token retries
// with backoff until stamped or ctx ends; it reports whether every token was stamped.
func (c *custodySession) abandon(ctx context.Context) bool {
	for _, ref := range c.outstanding() {
		for attempt := 1; ; attempt++ {
			call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
			_, err := c.tokens.Abandon(call, c.uid, ref.cid, ref.token)
			cancel()
			if err == nil {
				c.m.custodyTokens.WithLabelValues("abandon", "ok").Inc()
				break
			}
			c.m.custodyTokens.WithLabelValues("abandon", "error").Inc()
			ceiling := min(time.Duration(1<<min(attempt, maxCloseBackoffExponent))*time.Second, closeRetryMax)
			select {
			case <-ctx.Done():
				return false
			case <-time.After(ceiling/2 + rand.N(ceiling/2+1)):
			}
		}
		delete(c.pendingClears, ref)
		if c.minted[ref.cid] == ref.token {
			delete(c.minted, ref.cid)
			c.forgetLease(ref.cid)
		}
	}
	return true
}

// sealLabel bounds seal_record_audio's refusal reasons to a closed metric label set.
func sealLabel(o sealOutcome) string {
	switch o {
	case sealDone:
		return "sealed"
	case sealProducerPending, "upload_failed", "deleted", "not_batch_owner", "already_sealed":
		return string(o)
	}
	return "other"
}
