package pipelinehttpstore

import (
	"context"
	"maps"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Batch applies one worker request under independent owner fences.
func (s Store) Batch(ctx context.Context, c apix.Call, b pipelinehttp.Batch) (pipelinehttp.BatchResult, error) {
	out := pipelinehttp.BatchResult{Accepted: []string{}, Leases: []row{}, Held: map[string]string{}, Retry: map[string]int{}}
	if b.Action == "pull" {
		err := s.pull(ctx, c, b, &out)
		return out, err
	}
	if b.Action == "authorize-compute" {
		budget, e := strconv.ParseFloat(b.Budget, 64)
		if e != nil || math.IsInf(budget, 0) || math.IsNaN(budget) {
			budget = 4
		}
		bounded, cancel := context.WithTimeout(ctx, time.Duration(max(4, min(8, budget))*float64(time.Second)))
		defer cancel()
		return s.admit(bounded, c, b, out)
	}
	for _, l := range b.Leases {
		ok, err := s.transition(ctx, c, b, l)
		if err != nil && !blocked(err) {
			return out, err
		}
		if ok && err == nil {
			out.Accepted = append(out.Accepted, l.SegmentID)
			continue
		}
		out.Retry[l.SegmentID] = 30
		if blocked(err) {
			out.Held[l.SegmentID] = "privacy_blocked"
		}
	}
	return out, nil
}

func (s Store) transition(ctx context.Context, c apix.Call, b pipelinehttp.Batch, l pipelinehttp.Lease) (bool, error) {
	ref, err := docstore.Doc(jobs(b.Stage), l.SegmentID)
	if err != nil {
		return false, err
	}
	data, err := s.lookup(ctx, jobs(b.Stage), l.SegmentID)
	if err != nil || len(data) == 0 {
		return false, err
	}
	accepted := false
	err = s.fenced(ctx, c, ownerOf(data), ref, func(tx *docstore.Tx, m row) error {
		patch, ok := transition(m, b, l, seconds(s.Clock.Now()))
		accepted = ok
		if !ok || patch == nil {
			return nil
		}
		if patch["state"] == "ready" {
			linked, e := enqueue(tx, b.Stage, l.SegmentID, m, patch)
			if !linked || e != nil {
				accepted = false
				return e
			}
		}
		return tx.Update(ref, patch)
	})
	return accepted, err
}

func transition(m row, b pipelinehttp.Batch, l pipelinehttp.Lease, now float64) (row, bool) {
	switch b.Action {
	case "requeue-record":
		cause := rules.ComputeDeadCause(text(m["dead_letter_reason"]))
		if m["state"] != "dead" || !cause.IsRecordDeadLetter() {
			return nil, false
		}
		return row{
			"state": "record_pending", "available_at": now, "merge_pending": false,
			"dead_letter_reason": nil, "record_dead_letter_at": nil, "record_dead_letter_deadline_at": nil,
		}, true
	case "redrive-dead", "requeue-quarantined":
		return redrive(m, b.Action, now)
	}
	if m["token"] != l.Token {
		return nil, false
	}
	if b.Action == "complete" && (m["state"] == "result_ready" || m["state"] == "committed") {
		existing, expected := maps.Clone(as[row](m["result"])), maps.Clone(b.Result)
		for _, k := range []string{"language_receipt", "worker_image_digest"} {
			if existing[k] == nil || expected[k] == nil {
				delete(existing, k)
				delete(expected, k)
			}
		}
		a, e := canonical(existing)
		d, err := canonical(expected)
		return nil, e == nil && err == nil && a == d
	}
	if m["state"] != "leased" || number(m["lease_until"]) <= now {
		return nil, false
	}
	switch b.Action {
	case "heartbeat":
		return row{"lease_until": max(now+120, number(m["lease_until"]))}, true
	case "fail":
		return failurePatch(m, now), true
	case "complete":
		return row{"state": "result_ready", "result": b.Result, "ready_at": now}, m["requires_compute_admission"] != true || m["compute_admission_token"] == l.Token
	}
	return nil, false
}

func (s Store) pull(ctx context.Context, c apix.Call, b pipelinehttp.Batch, out *pipelinehttp.BatchResult) error {
	capacity := b.Capacity
	age := seconds(s.Clock.Now()) - capacity.Observed
	if age < 0 || age > 15 || capacity.Slots > 32 || capacity.Reserved < 0 || capacity.Slots < capacity.Reserved || capacity.MaxSeconds <= 0 || capacity.MaxSeconds > 7200 || capacity.Slots == 0 {
		return nil
	}
	scan := docstore.GroupScan{Collection: jobs(b.Stage), Filters: []docstore.Filter{{Field: "state", Operator: "==", Value: "ready"}}, Fields: []string{"owner_id"}, Limit: 100}
	rows, err := s.DB.ScanCollection(ctx, scan)
	if err != nil {
		return err
	}
	for _, candidate := range rows {
		if len(out.Leases) >= min(capacity.Limit, capacity.Slots) {
			break
		}
		_, id, _ := strings.Cut(candidate.Path, "/")
		ref, e := docstore.Doc(scan.Collection, id)
		if e != nil {
			return e
		}
		lease, e := s.lease(ctx, c, ref, candidate, b, len(out.Leases))
		if blocked(e) {
			continue
		}
		if e != nil {
			return e
		}
		if lease != nil {
			out.Leases = append(out.Leases, lease)
		}
	}
	return nil
}

func (s Store) lease(ctx context.Context, c apix.Call, ref docstore.Ref, candidate docstore.ScanRow, b pipelinehttp.Batch, used int) (row, error) {
	capacity := b.Capacity
	var lease row
	err := s.fenced(ctx, c, ownerOf(candidate.Fields), ref, func(tx *docstore.Tx, m row) error {
		lease = nil
		now := seconds(s.Clock.Now())
		if m["state"] != "ready" || number(m["available_at"]) > now || number(m["duration_seconds"]) > capacity.MaxSeconds+1.0/32000 || m["fresh_capture"] != true && used >= capacity.Slots-capacity.Reserved {
			return nil
		}
		ok, e := detachHead(tx, b.Stage, m)
		if e != nil || !ok {
			return e
		}
		item := row{}
		for field := range strings.FieldsSeq("segment_id owner_id capture_at audio_uri duration_seconds priority unit_kind conversation_id privacy_generation requires_compute_admission shadow timing_store language_receipt_enabled capture_time_trust capture_source_conversation_id source_reuse_key source_alias_of source_conversation_ids receipt_clock_group live_receipt_overlap_samples journal_generation") {
			if m[field] != nil {
				item[field] = m[field]
			}
		}
		for field, fallback := range (row{"unit_kind": "conversation", "conversation_id": nil, "privacy_generation": nil, "requires_compute_admission": false, "shadow": false, "timing_store": nil, "language_receipt_enabled": nil}) {
			if item[field] == nil {
				item[field] = fallback
			}
		}
		patch := row{"state": "leased", "token": token(), "attempt": int64(number(m["attempt"])) + 1, "lease_until": now + 120}
		lease = row{"item": item, "token": patch["token"], "attempt": patch["attempt"], "lease_until": patch["lease_until"]}
		return tx.Update(ref, patch)
	})
	return lease, err
}
