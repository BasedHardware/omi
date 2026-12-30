package main

import (
	"context"
	"crypto/rand"
	"errors"
	"maps"
	"math/big"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The process-scope half of a custody session: after its socket ends, the drain registry
// runs drain (exact-token clears, then seals) and, for a settled socket at capacity or
// shutdown, abandon. Ports finish_recording and abandon_recordings
// (backend/utils/pusher_record_barrier.py).

// drain releases every requested conversation at process scope: exact-token clear, then
// seal, retried with backoff while the process lives (keep_close_pending). It returns when
// every request settled or ctx ends.
func (c *custodySession) drain(ctx context.Context) {
	if c.pendingWake != "" {
		wakeLearning(ctx, c.speaker, c.uid, c.pendingWake, c.log)
		c.pendingWake = ""
	}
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
	return closeAttempt{custodySession: c}.finish(ctx, cid)
}

// A live scan yields custodyMu only during I/O. A disconnected drain owns
// the session exclusively and runs the same transitions without a lock.
type closeAttempt struct {
	*custodySession
	live *connection
}

func (c closeAttempt) outsideLock(call func()) {
	if c.live != nil {
		c.live.custodyMu.Unlock()
		defer c.live.custodyMu.Lock()
	}
	call()
}

// Recheck after unlocked I/O. A 103 can supersede a request even when
// the resumed recording has no open PCM (before audio or after a cut).
func (c *custodySession) closeReady(cid string) bool {
	return slices.Contains(c.closeRequests, cid) && (cid != c.conversation || c.buffer.Bytes() == 0)
}

func (c closeAttempt) finish(ctx context.Context, cid string) bool {
	if c.fenced || c.uploadFailed || c.failed[cid] || c.blocked[cid] {
		c.retire(cid)
		return true // A held tail is not a successful drain.
	}
	if c.now().Before(c.retryAt[cid]) {
		return false
	}
	// Pathless closes also schedule a playback scan (finish_ready_records).
	if !c.marked[cid] && !c.deleted[cid] {
		c.owed[cid] = true
	}
	if c.owed[cid] {
		c.writeDebt(ctx, []string{cid}, markerAttempt)
		if c.owed[cid] {
			return c.retry(cid)
		}
	}
	if c.fenced {
		c.retire(cid)
		return true // The Mark was refused for a deleting owner: its executor owns the tokens.
	}
	if c.live != nil && (c.latched() || len(c.retained) > 0 || !c.closeReady(cid) || c.failed[cid] || c.blocked[cid] || c.uploadFailed) {
		return false
	}
	return c.releaseProducer(ctx, cid)
}

func (c closeAttempt) releaseProducer(ctx context.Context, cid string) bool {
	if token, ok := c.minted[cid]; ok {
		c.pendingClears[tokenRef{cid, token}] = struct{}{}
	}
	// A returning legacy producer must register a fresh token before buffering.
	delete(c.checked, cid)
	c.forgetLease(cid)
	for ref := range c.pendingClears {
		if ref.cid != cid {
			continue
		}
		call, cancel, ok := c.admitClose(ctx)
		if !ok {
			return c.retryAdmission(cid)
		}
		var err error
		c.outsideLock(func() { err = c.tokens.Clear(call, c.uid, cid, ref.token) })
		cancel()
		if c.stopRetained(cid, err) {
			return true
		}
		if err != nil {
			c.m.barrierFailures.WithLabelValues("finish").Inc()
			c.m.custodyTokens.WithLabelValues("clear", "error").Inc()
			return c.retry(cid)
		}
		c.m.custodyTokens.WithLabelValues("clear", "ok").Inc()
		delete(c.pendingClears, ref)
		if c.minted[cid] == ref.token {
			delete(c.minted, cid)
		}
		if c.checked[cid] || c.fenced || (c.live != nil && (c.unresolved || !c.closeReady(cid))) {
			return false
		}
	}
	return c.sealDrained(ctx, cid)
}

func (c closeAttempt) sealDrained(ctx context.Context, cid string) bool {
	if c.live != nil && c.live.ended.Load() {
		return false
	}
	call, cancel, ok := c.admitClose(ctx)
	if !ok {
		return c.retryAdmission(cid)
	}
	var outcome sealOutcome
	var projection pushdrecord.Projection
	var err error
	c.outsideLock(func() { outcome, projection, err = c.tokens.Seal(call, c.uid, cid) })
	cancel()
	if c.stopRetained(cid, err) {
		return true
	}
	if err != nil {
		c.m.barrierFailures.WithLabelValues("seal").Inc()
		c.m.custodyTokens.WithLabelValues("seal", "error").Inc()
		return c.retry(cid)
	}
	label := sealLabel(outcome)
	c.m.custodySeals.WithLabelValues(label).Inc()
	switch label {
	case "repair_hold", "producer_pending", "upload_failed", "not_batch_owner", "deleted":
		c.m.sealRefusals.WithLabelValues(label).Inc()
	}
	if outcome == sealDone && projection.SealedAt > 0 && c.speaker != nil {
		switch {
		case projection.Ready && c.live != nil && c.live.ended.Load():
			// Only the first seal returns the projection. Carry its wake past the tail.
			c.pendingWake = cid
		case projection.Ready:
			c.outsideLock(func() { wakeLearning(ctx, c.speaker, c.uid, cid, c.log) })
		case c.drains != nil:
			c.drains.awaitAudio(ctx, c.tokens, c.speaker, c.uid, cid, projection.SealedAt)
		}
	}
	// Never retire a producer, or a recording a 103 returned to, that arrived during Seal or its wake.
	// The next audio registers a fresh token, which reopens the record, and a later close seals it again.
	if c.checked[cid] || (c.live != nil && !c.closeReady(cid)) {
		return false
	}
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
	c.retryAt[cid] = c.now().Add(jitter(ceiling))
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
	return c.abandonMatching(ctx, nil)
}

func (c *custodySession) abandonMatching(ctx context.Context, match func(string) bool) bool {
	for _, ref := range c.outstanding() {
		if match != nil && !match(ref.cid) {
			continue
		}
		if c.blocked[ref.cid] {
			continue
		}
		if !c.abandonToken(ctx, ref) {
			return false
		}
		delete(c.pendingClears, ref)
		if c.minted[ref.cid] == ref.token {
			delete(c.minted, ref.cid)
			c.forgetLease(ref.cid)
		}
	}
	return true
}

// jitter is random.uniform(ceiling / 2, ceiling), Python's close retry spacing.
func jitter(ceiling time.Duration) time.Duration {
	return uniformDelay(ceiling/2, ceiling)
}

func uniformDelay(low, ceiling time.Duration) time.Duration {
	n, err := rand.Int(rand.Reader, big.NewInt(int64(ceiling-low)+1))
	if err != nil {
		return ceiling
	}
	return low + time.Duration(n.Int64())
}

// sealLabel bounds seal_record_audio's refusal reasons to a closed metric label set.
func sealLabel(o sealOutcome) string {
	switch o {
	case sealDone:
		return "sealed"
	case sealProducerPending, "repair_hold", "upload_failed", "deleted", "not_batch_owner", "already_sealed":
		return string(o)
	}
	return "other"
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
		c.stopRetained(cid, err)
		c.m.barrierFailures.WithLabelValues("failure_marker").Inc()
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
	if slices.Contains(c.closeRequests, cid) {
		return
	}
	if len(c.closeRequests) < maxSocketRecordings {
		c.closeRequests = append(c.closeRequests, cid)
	}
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

func (c *custodySession) abandonToken(ctx context.Context, ref tokenRef) bool {
	for attempt := 1; ; attempt++ {
		if call, cancel, ok := c.admitClose(ctx); ok {
			_, err := c.tokens.Abandon(call, c.uid, ref.cid, ref.token)
			cancel()
			if c.stopRetained(ref.cid, err) {
				return true
			}
			if err == nil {
				c.m.custodyTokens.WithLabelValues("abandon", "ok").Inc()
				return true
			}
			c.m.barrierFailures.WithLabelValues("abandon").Inc()
			c.m.custodyTokens.WithLabelValues("abandon", "error").Inc()
		}
		ceiling := min(time.Duration(1<<min(attempt, maxCloseBackoffExponent))*time.Second, closeRetryMax)
		select {
		case <-ctx.Done():
			return false
		case <-time.After(jitter(ceiling)):
		}
	}
}

const markerAttempt = 1250 * time.Millisecond

// A failed best-effort marker remains owed for the drain.
func (c *custodySession) markDebt(ctx context.Context) {
	closeAttempt{custodySession: c}.writeDebt(ctx, slices.Sorted(maps.Keys(c.owed)), markerAttempt)
}

func (c closeAttempt) writeDebt(ctx context.Context, cids []string, timeout time.Duration) {
	if len(cids) == 0 || c.fenced {
		return
	}
	// Take only this batch. A new commit during Mark owns a separate obligation.
	for _, cid := range cids {
		delete(c.owed, cid)
	}
	call, cancel := context.WithTimeout(ctx, timeout)
	var err error
	c.outsideLock(func() { err = c.debt.Mark(call, c.uid, cids) })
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
		for _, cid := range cids {
			if !c.fenced && !c.blocked[cid] && !c.deleted[cid] {
				c.owed[cid] = true
			}
		}
		c.m.debtWrites.WithLabelValues("marker_write_failed").Inc()
		c.m.custodyDebt.WithLabelValues("error").Inc()
		c.log.Warn("pushd custody projection debt not marked", "error_type", errorType(err))
		return
	}
	c.m.debtWrites.WithLabelValues("persisted").Add(float64(len(cids)))
	c.m.custodyDebt.WithLabelValues("marked").Add(float64(len(cids)))
	for _, cid := range cids {
		if len(c.marked) >= maxSocketRecordings {
			clear(c.marked)
		}
		c.marked[cid] = true
	}
}
