package main

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A lease is producer liveness, not permission to keep processing audio.
func (c *custodySession) checkRetention(ctx context.Context, cid string) error {
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	defer cancel()
	err := c.tokens.CheckRetention(call, c.uid, cid)
	if err == nil || c.stopRetained(cid, err) {
		return nil
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		c.fenced = true
		c.discard()
		return errCustodyFenced
	}
	c.unresolved = true
	c.hold(cid)
	return errCustodyUnresolved
}

// stopRetained retires only local obligations. The stored token belongs to
// the retained capture and must not be cleared, failed or abandoned.
func (c *custodySession) stopRetained(cid string, err error) bool {
	if !errors.Is(err, pushdrecord.ErrRetained) {
		return false
	}
	c.blockRetention(cid)
	return true
}

func (c *custodySession) blockRetention(cid string) {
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
}

// A successful Begin or Renew has already checked the marker in this run.
// An earlier run's lease cannot prove that retention is still absent.
func (c *custodySession) beforeAppend(ctx context.Context, cid string) error {
	cached := c.checked[cid] || c.failed[cid]
	c.begin(ctx, cid)
	if c.blocked[cid] {
		return nil
	}
	_, renewed := c.renew(ctx, cid)
	if renewed || c.blocked[cid] || (!cached && !c.failed[cid]) {
		return nil
	}
	return c.checkRetention(ctx, cid)
}
