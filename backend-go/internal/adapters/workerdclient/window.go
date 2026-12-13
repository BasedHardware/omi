package workerdclient

import (
	"context"
	"errors"
	"math"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
)

type identity struct {
	Owner   string `json:"owner_id"`
	Epoch   int64  `json:"engine_epoch"`
	Segment string `json:"segment_id"`
	Job     string `json:"job_key"`
	Token   string `json:"token"`
}

func (i identity) fields() map[string]any {
	return map[string]any{"owner_id": i.Owner, "engine_epoch": i.Epoch, "segment_id": i.Segment, "job_key": i.Job, "token": i.Token}
}

type item struct {
	Segment         string    `json:"segment_id"`
	Ordinal         int       `json:"ordinal"`
	Capture         float64   `json:"capture_at"`
	Seconds         float64   `json:"duration_seconds"`
	Kind            string    `json:"unit_kind"`
	Priority        int       `json:"priority"`
	Fresh           bool      `json:"fresh_capture"`
	Audio           Object    `json:"audio"`
	Custody         time.Time `json:"custody_deadline"`
	Conversation    string    `json:"conversation_id"`
	Source          string    `json:"capture_source_conversation_id"`
	Privacy         *int64    `json:"privacy_generation"`
	Timing          string    `json:"timing_store"`
	Trust           string    `json:"capture_time_trust"`
	LanguageReceipt bool      `json:"language_receipt_enabled"`
	Admission       bool      `json:"requires_compute_admission"`
	Route           string    `json:"route"`
	Funding         string    `json:"funding"`
	Recognizer      string    `json:"recognizer"`
	Language        string    `json:"language"`
	Reason          string    `json:"route_reason"`
}

type claim struct {
	identity
	Attempt   int       `json:"attempt"`
	Until     time.Time `json:"lease_until"`
	Operation string    `json:"operation"`
	Item      item      `json:"item"`
}

func (l claim) valid(now time.Time) bool {
	i := l.Item
	token, err := strconv.ParseInt(l.Token, 10, 64)
	job, jobErr := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: l.Owner, Epoch: l.Epoch, SegmentID: l.Segment})
	return err == nil && token > 0 && strconv.FormatInt(token, 10) == l.Token && jobErr == nil && job.Key == l.Job &&
		len(l.Owner) <= 256 && len(l.Segment) <= 128 && !strings.ContainsAny(l.Job, "/\x00\r\n") &&
		l.Attempt > 0 && l.Operation != "" && len(l.Operation) <= 256 && now.Before(l.Until) && now.Before(i.Custody) &&
		i.Segment == l.Segment && i.Privacy != nil && *i.Privacy >= 0 && i.Route == "parakeet" &&
		(i.Funding == "platform" || i.Funding == "already_paid" || i.Funding == "byok") &&
		i.Kind == "capture_span" && i.Admission && i.Priority >= 0 && i.Priority <= 2 && i.Capture >= 0 &&
		i.Seconds > 0 && math.Round(i.Seconds*16000) >= 1 && math.Round(i.Seconds*16000) <= 1800*16000 &&
		i.Audio.Generation > 0 && strings.HasPrefix(i.Audio.URI, "gs://") && !strings.ContainsAny(i.Audio.URI, "?#") && len(i.Language) <= 32
}

// Window is a single-use Source. Close returns any unclaimed reservations.
type Window struct {
	client  *Client
	Units   []gpufeed.Unit
	mu      sync.Mutex
	pending map[gpufeed.Unit]claim
}

// Pull reserves a finite window. Workerd owns ordering and backfill selection.
func (c *Client) Pull(ctx context.Context, limit, backfill int) (*Window, error) {
	if limit < 1 || limit > 32 || backfill < 0 || backfill > limit {
		return nil, errors.New("invalid pull credits")
	}
	var response struct {
		Version int     `json:"version"`
		Leases  []claim `json:"leases"`
	}
	err := c.call(ctx, "pull", map[string]any{"limit": limit, "backfill_slots": backfill, "max_item_seconds": 1800, "wait_ms": 250}, &response)
	if err != nil {
		return nil, err
	}
	if response.Leases == nil || len(response.Leases) > limit {
		return nil, errors.New("unexpected lease count")
	}
	w := &Window{client: c, pending: make(map[gpufeed.Unit]claim)}
	owners := map[string]uint64{}
	seen := map[string]bool{}
	for _, l := range response.Leases {
		if !l.valid(c.clock.Now()) || seen[l.Segment] {
			return nil, errors.New("invalid compute lease")
		}
		seen[l.Segment] = true
		if owners[l.Owner] == 0 {
			owners[l.Owner] = uint64(len(owners) + 1)
		}
		id := c.next.Add(1)
		u := gpufeed.Unit{ID: id, Owner: owners[l.Owner], Samples: int(math.Round(l.Item.Seconds * 16000)), Fresh: l.Item.Fresh}
		w.Units = append(w.Units, u)
		w.pending[u] = l
	}
	return w, nil
}

// Close is called after the feed drains, including early consumer loss.
func (w *Window) Close(ctx context.Context) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	var err error
	for u, l := range w.pending {
		if w.client.clock.Now().Before(l.Until) {
			err = errors.Join(err, w.client.settle(ctx, "release", l.fields()))
		}
		delete(w.pending, u)
	}
	return err
}

// Claim checks ownership before reading any bytes and starts a bounded heartbeat.
func (w *Window) Claim(parent context.Context, u gpufeed.Unit) (context.Context, *Lease, error) {
	w.mu.Lock()
	l, ok := w.pending[u]
	delete(w.pending, u)
	w.mu.Unlock()
	if !ok || !l.valid(w.client.clock.Now()) {
		return parent, nil, ErrLost
	}
	ctx, stop := context.WithDeadline(parent, l.Item.Custody)
	a := &Lease{id: u.ID, claim: l, client: w.client, stop: stop, done: make(chan struct{})}
	until, err := a.heartbeat(ctx, l.Until)
	if err != nil {
		stop()
		return parent, nil, err
	}
	a.returnUnused = func() {
		// An expired, canceled or ambiguous paid attempt belongs to workerd.
		if ctx.Err() == nil {
			if err := a.settle(ctx, "release", a.fields()); err != nil {
				a.stop()
			}
		}
	}
	go a.renew(ctx, until)
	return ctx, a, nil
}
