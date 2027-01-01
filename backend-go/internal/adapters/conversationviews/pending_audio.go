package conversationviews

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// pendingAudio mirrors utils/conversations/v3/pending_audio.py. A legacy or held-out
// Home falls through to stored detail. Only a completed card lookup can answer 404:
// the phone drops its processing row on that response.
func (s *Store) pendingAudio(ctx context.Context, call apix.Call, id string) (json.RawMessage, error) {
	l := s.list
	if l.cfg.Redis == nil {
		return nil, refusal{reasonPendingAudioRead, conversations.ErrPendingAudio}
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	now := l.clk.Now().UTC().Truncate(time.Microsecond)
	// No page-mode header: ReadFacts stops after v3 and holdout admission.
	req := readmodel.ListRequest{Owner: call.Tenant(), Now: now, Statuses: []string{"processing", "completed"}}
	var facts homemode.Facts
	var stretch audioStretch
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		facts = homemode.ReadFacts(ctx, tx, l.cfg.Redis, l.cfg.Caches, req, l.cfg.Env)
		if !facts.V3 || facts.HeldOut || (s.batchStage != "prod" && s.batchStage != "dev") {
			return nil
		}
		var err error
		stretch, err = readPendingStretch(tx, s.batchStage, now)
		return err
	})
	l.metrics.homeFaults(facts.Faults)
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrOwnerMismatch) {
		return nil, err
	}
	if err != nil || ctx.Err() != nil {
		return nil, refusal{reasonPendingAudioRead, conversations.ErrPendingAudio}
	}
	if !facts.V3 || facts.HeldOut {
		return nil, nil
	}
	if stretch.start == 0 {
		return nil, conversations.ErrMissing
	}
	start := audioTime(stretch.start)
	row := readmodel.Served{
		"id": id, "v3_derived": true, "created_at": start, "started_at": start, "finished_at": audioTime(stretch.arrived),
		"source": "omi", "status": "processing", "tile_state": "transcribing",
		"discarded": false, "title_locked": false, "summary_retryable": false,
		"transcript_segments": []any{}, "audio_files": []any{},
		"structured": map[string]any{"title": "", "overview": "", "emoji": "", "sections": []any{}, "participants": []any{}},
	}
	if homeproject.StepEnabled(l.cfg.Home) {
		row["home_step"] = "transcribing"
	}
	return convwire.Encode(row, s.ObserveDamage)
}

const audioGap = 300 // seconds

type audioUnit struct{ start, duration, queued float64 }
type audioStretch struct{ start, end, duration, arrived float64 }

func audioTime(epoch float64) time.Time {
	whole, frac := math.Modf(epoch)
	return time.Unix(int64(whole), int64(math.RoundToEven(frac*1e6))*1000).UTC()
}

func readPendingStretch(tx docstore.TenantReadTx, stage string, now time.Time) (audioStretch, error) {
	const limit = 160
	at := float64(now.UnixMicro()) / 1e6
	since := at - 2*60*60
	// Pages are inclusive. Python retains the last state for each repeated timing triple.
	units := make(map[audioUnit]bool)
	for range 3 {
		page, err := tx.RecentPendingAudio(stage, since, limit)
		if err != nil {
			return audioStretch{}, err
		}
		var last float64
		for _, row := range page {
			last = seconds(row["capture_at"])
			unit := audioUnit{last, seconds(row["duration_seconds"]), seconds(row["enqueued_at"])}
			units[unit] = audioWaiting(row)
		}
		if len(page) < limit || !(last > since) {
			break
		}
		since = last
	}
	stretch := newestAudioStretch(units, at)
	if stretch.start == 0 {
		return stretch, nil
	}
	return excludeRepresented(tx, now, stretch)
}

func excludeRepresented(tx docstore.TenantReadTx, now time.Time, stretch audioStretch) (audioStretch, error) {
	// recent_windows projects the owner's first 100 v3 windows, including hidden ones.
	q := docstore.Stream{
		Collection: "conversations", Limit: 100,
		Fields: []string{"started_at", "finished_at", "recording", "deleted", "discarded", "status"},
		Filters: []docstore.Filter{
			{Field: "v3_derived", Operator: "==", Value: true},
			{Field: "finished_at", Operator: ">=", Value: audioTime(stretch.start - audioGap)},
			{Field: "started_at", Operator: "<=", Value: now.Add(5 * time.Minute)},
		},
		Orders: []docstore.ScanOrder{{Field: "finished_at"}},
	}
	represented := false
	err := tx.StreamChildren(q, func(r docstore.ScanRow) (bool, error) {
		row := r.Fields
		start, okStart := row["started_at"].(time.Time)
		end, okEnd := row["finished_at"].(time.Time)
		if okStart && okEnd && !truthy(row["recording"]) && !truthy(row["deleted"]) && !truthy(row["discarded"]) {
			reach := 0.0
			if row["status"] == "in_progress" {
				reach = audioGap
			}
			represented = represented || (float64(start.UnixMicro())/1e6 < stretch.end+reach && float64(end.UnixMicro())/1e6 > stretch.start-reach)
		}
		return false, nil
	})
	if represented {
		return audioStretch{}, err
	}
	return stretch, err
}

func audioWaiting(row map[string]any) bool {
	switch row["state"] {
	case "ready", "leased", "retry", "provider_pending", "provider_running":
	default:
		return false
	}
	switch row["recovery_state"] {
	case "held", "failed_held", "cancelled":
		return false
	}
	decision, ok := row["compute_decision"].(map[string]any)
	return !ok || decision["outcome"] != "held"
}

func newestAudioStretch(units map[audioUnit]bool, now float64) audioStretch {
	var spans []audioUnit
	for u, waiting := range units {
		if waiting && u.start > 0 && u.duration > 0 {
			spans = append(spans, u)
		}
	}
	slices.SortFunc(spans, func(a, b audioUnit) int {
		return cmp.Or(cmp.Compare(a.start, b.start), cmp.Compare(a.duration, b.duration))
	})
	var stretches []audioStretch
	for _, u := range spans {
		if len(stretches) == 0 || u.start-stretches[len(stretches)-1].end > audioGap {
			stretches = append(stretches, audioStretch{start: u.start})
		}
		current := &stretches[len(stretches)-1]
		current.end = max(current.end, u.start+u.duration)
		current.duration += u.duration
	}
	var newest audioStretch
	for _, stretch := range slices.Backward(stretches) {
		if stretch.duration >= 60 && now-stretch.end >= 120 {
			newest = stretch
			break
		}
	}
	// Arrival can be later than capture. Even a waiting unit with no usable
	// duration contributes its enqueue time if it lies inside the stretch.
	newest.arrived = newest.end
	for u, waiting := range units {
		if waiting && u.start >= newest.start && u.start <= newest.end && u.queued > newest.arrived {
			newest.arrived = u.queued
		}
	}
	return newest
}
