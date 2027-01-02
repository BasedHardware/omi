package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func readCloseNotify(lookup lookupEnv) func(string) bool {
	const key = "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED"
	enabled, _ := lookup(key)
	switch strings.ToLower(strings.TrimSpace(enabled)) {
	case "true", "on", "yes", "1":
	default:
		return nil
	}
	if outbox, _ := lookup("AUDIO_DURABLE_OUTBOX_ENABLED"); strings.EqualFold(strings.TrimSpace(outbox), "false") {
		return nil
	}
	percent := 100.0
	if raw, ok := lookup(key + "_SERVE_PERCENT"); ok {
		value, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
		percent = 0
		if err == nil && value > 0 && value <= 100 {
			percent = value
		}
	}
	raw, _ := lookup(key + "_SERVE_UID_SHA256S")
	digests := strings.Split(strings.ToLower(raw), ",")
	return func(uid string) bool {
		if uid == "" {
			return false
		}
		if listen.Bucket(uid, strings.ToLower(key)) < percent {
			return true
		}
		sum := sha256.Sum256([]byte(uid))
		digest := hex.EncodeToString(sum[:])
		return slices.ContainsFunc(digests, func(d string) bool { return strings.TrimSpace(d) == digest })
	}
}

func (c *connection) control(ctx context.Context, p pushd.Process) {
	d := c.custody
	cid := p.ConversationID
	base := p.Watermark
	var status string
	if p.Phase == pushd.ClosePrepare {
		status, base = c.protocol.Prepare(p, d.closeRequests)
		if status == "prepared" && !c.protocol.Terminal(cid) {
			d.begin(ctx, cid)
			if !d.registered[cid] {
				status = "producer_unavailable"
			}
		}
	} else {
		status = c.protocol.Validate(p)
		if status == "accepted" || status == "aborted" {
			if d.conversation == cid && !d.latched() && c.custodyFailed(d.cut(ctx)) {
				return
			}
			c.protocol.Accept(p)
			if status == "accepted" {
				d.requestClose(cid)
			}
		}
	}
	c.act(ctx, pushd.Action{Kind: pushd.ActReply, Reply: pushd.RecordCloseResultFrame(cid, p.RequestID, p.Phase, status, base)})
}

func (c *custodySession) removeClose(cid string) {
	c.closeRequests = slices.DeleteFunc(c.closeRequests, func(id string) bool { return id == cid })
}

// The projection worker in Python also scans while the socket is quiet.
// Keep the timer installed through I/O so dispatch cannot start a second scan.
func (c *connection) scheduleScan(ctx context.Context) {
	d := c.custody
	if c.closeScan != nil || d.latched() || len(d.closeRequests) == 0 || c.ended.Load() || ctx.Err() != nil {
		return
	}
	if c.protocol != nil && !slices.ContainsFunc(d.closeRequests, c.protocol.Terminal) {
		return
	}
	c.closeScan = time.AfterFunc(c.srv.consumerInterval(), func() { c.scanCloses(ctx) })
}

func (c *connection) scanCloses(ctx context.Context) {
	c.custodyMu.Lock()
	defer c.custodyMu.Unlock()
	if c.ended.Load() || c.isClosing() || ctx.Err() != nil {
		return
	}
	c.scanDone = make(chan struct{})
	d := c.custody
	attempt := closeAttempt{d, c}
	// Dispatch may add or supersede requests while a store call is in flight.
	for _, cid := range slices.Clone(d.closeRequests) {
		if d.latched() || len(d.retained) > 0 || c.ended.Load() || ctx.Err() != nil {
			break
		}
		if (c.protocol != nil && !c.protocol.Terminal(cid)) || !d.closeReady(cid) {
			continue
		}
		if attempt.finish(ctx, cid) {
			d.removeClose(cid)
			if c.protocol != nil {
				c.protocol.Retire(cid)
			}
		}
	}
	close(c.scanDone)
	c.scanDone = nil
	c.closeScan = nil
	c.scheduleScan(ctx)
}

// Uncommitted prepares survive disconnect as abandoned producers. Neither
// a rollover nor the implicit close in tail may release their token.
func (c *connection) holdPrepared(ctx context.Context) {
	d := c.custody
	if c.protocol == nil || d.fenced {
		return
	}
	d.closeRequests = slices.DeleteFunc(d.closeRequests, c.protocol.Prepared)
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	defer cancel()
	d.abandonMatching(call, c.protocol.Prepared)
}
