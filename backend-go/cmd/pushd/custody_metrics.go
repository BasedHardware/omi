package main

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// One socket may retain multiple windows. An existing receipt covers only its own window.
func (c *custodySession) hasUnreceiptedAudio() bool {
	return c.buffer.Bytes() > 0 || len(c.retained) > 1 || (len(c.retained) == 1 && !c.storedHead)
}

func (c *custodySession) missing(reason, mode string) {
	if c.missingReason == "" {
		c.missingReason, c.missingMode = reason, mode
	}
}

func (c *custodySession) observeCommitFailure(err error) {
	// The commit path drops this tombstoned conversation and its later runs.
	// ErrDeleted alone is ambiguous: CheckCommitted also reports an in-flight gate.
	if err == nil || errors.Is(err, pushdowner.ErrConversationDeleted) {
		return
	}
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
	if errors.Is(err, pushdcustody.ErrDeleted) ||
		errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, pushdowner.ErrDestructiveOperation) {
		reason = "deletion_gate"
	}
	c.missing(reason, mode)
}

func (c *custodySession) recordUnreceipted() {
	if c.hasUnreceiptedAudio() {
		c.missing("other", "unknown")
	}
	if c.missingReason != "" {
		c.m.unreceiptedSessions.WithLabelValues(c.missingReason, c.missingMode).Inc()
	}
}

func (c *custodySession) noteRefusal(cid string, size int) {
	if size == 0 || c.deleted[cid] {
		return
	}
	// A debt marker may fence the socket after a receipt. Only later audio is missing.
	if c.fenced {
		c.missing("deletion_gate", "unknown")
	} else {
		c.missing("other", "unknown")
	}
}

func (c *custodySession) noteFencedAudio() {
	if c.hasUnreceiptedAudio() {
		c.missing("deletion_gate", "unknown")
	}
}
