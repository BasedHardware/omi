package pipelinehttpstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ComputePolicy reserves a priced unit under its lease identity. Implementations
// must return the same decision for repeat calls with the same token.
type ComputePolicy interface {
	Reserve(context.Context, apix.Call, Reservation) (Decision, error)
}

// Reservation contains the durable rate inputs, never client-supplied prices.
type Reservation struct {
	Owner, Stage, Segment, Token string
	Seconds                      float64
}

// Decision gives the worker either permission or a bounded hold.
type Decision struct {
	Allowed    bool
	Reason     string
	RetryAfter int
}

func (s Store) admit(ctx context.Context, c apix.Call, b pipelinehttp.Batch, out pipelinehttp.BatchResult) (pipelinehttp.BatchResult, error) {
	for _, l := range b.Leases {
		d, err := s.admitOne(ctx, c, b.Stage, l)
		if err == nil && d.Allowed {
			out.Accepted = append(out.Accepted, l.SegmentID)
			delete(out.Retry, l.SegmentID)
			continue
		}
		if blocked(err) {
			d.Reason = "privacy_blocked"
		}
		if d.Reason != "" {
			out.Held[l.SegmentID] = d.Reason
		}
		if d.RetryAfter <= 0 {
			d.RetryAfter = 30
		}
		out.Retry[l.SegmentID] = min(86400, d.RetryAfter)
	}
	return out, c.Err()
}

func (s Store) admitOne(ctx context.Context, c apix.Call, stage string, l pipelinehttp.Lease) (Decision, error) {
	ref, err := docstore.Doc(jobs(stage), l.SegmentID)
	if err != nil {
		return Decision{}, err
	}
	hint, err := s.lookup(ctx, jobs(stage), l.SegmentID)
	if err != nil || len(hint) == 0 {
		return Decision{}, err
	}
	owner := ownerOf(hint)
	var job row
	err = s.fenced(ctx, c, owner, ref, func(_ *docstore.Tx, m row) error { job = m; return nil })
	if err != nil || !current(job, l, seconds(s.Clock.Now())) {
		return Decision{}, err
	}
	d, err := s.price(ctx, c, stage, l, job)
	if err != nil {
		return Decision{}, err
	}
	if !d.Allowed && d.Reason != "allowance_exhausted" {
		return d, nil
	}
	err = s.fenced(ctx, c, owner, ref, func(tx *docstore.Tx, m row) error {
		now := seconds(s.Clock.Now())
		if !current(m, l, seconds(s.Clock.Now())) || number(m["duration_seconds"]) != number(job["duration_seconds"]) {
			return docstore.ErrOwnerMismatch
		}
		if !d.Allowed {
			return tx.Update(ref, row{"allowance_waited": true})
		}
		return tx.Update(ref, row{"compute_admission_token": l.Token, "compute_decision": row{"outcome": "allowed", "at": now, "reason": d.Reason}})
	})
	if err != nil {
		return Decision{}, err
	}
	return d, nil
}

func current(m row, l pipelinehttp.Lease, now float64) bool {
	return m["state"] == "leased" && m["token"] == l.Token && number(m["lease_until"]) > now
}

func (s Store) price(ctx context.Context, c apix.Call, stage string, l pipelinehttp.Lease, m row) (Decision, error) {
	if m["compute_admission_token"] == l.Token {
		return Decision{Allowed: true, Reason: "reserved"}, nil
	}
	duration := number(m["duration_seconds"])
	if duration <= 0 && m["idle_backlog"] != true {
		return Decision{Reason: "intake_missing", RetryAfter: 86400}, nil
	}
	if as[row](m["policy"])["provider_reason"] == "byok" {
		return Decision{Allowed: true, Reason: "byok"}, nil
	}
	if m["requires_compute_admission"] != true {
		return Decision{Allowed: true, Reason: "scope_disabled"}, nil
	}
	if s.Compute == nil {
		return Decision{}, nil
	}
	return s.Compute.Reserve(ctx, c, Reservation{ownerOf(m), stage, l.SegmentID, l.Token, duration})
}
