package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/secretmanager/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/renewallist"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	audioRenewalEnv = "GO_BATCH_AUDIO_RENEWAL"
	// renewalDailyMost is the most copies one UTC day may renew. The setting can only lower it.
	renewalDailyMost = 10_000
	renewalEvery     = 10 * time.Minute
	renewalPass      = 8 * time.Minute
	renewalPage      = 200
	// renewalListTerm is how long a read list is used before the secrets are read again.
	renewalListTerm = time.Hour
)

// audioRenewalConfig is the one setting. Unset or off renews nothing.
type audioRenewalConfig struct {
	// List and Key are full secret names. LeastEntries is the fewest entries a whole list can have.
	List         string `json:"list"`
	Key          string `json:"key"`
	LeastEntries int    `json:"least_entries"`
	DailyFiles   int    `json:"daily_files"`
}

func (c audioRenewalConfig) on() bool { return c.DailyFiles > 0 }

func readAudioRenewal(lookup lookupEnv) (audioRenewalConfig, error) {
	raw, _ := lookup(audioRenewalEnv)
	if raw == "" || raw == "off" {
		return audioRenewalConfig{}, nil
	}
	var c audioRenewalConfig
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&c) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		!renewallist.ValidName(c.List) || !renewallist.ValidName(c.Key) || c.List == c.Key ||
		c.LeastEntries < 1 || c.DailyFiles < 1 || c.DailyFiles > renewalDailyMost {
		return audioRenewalConfig{}, errors.New("invalid " + audioRenewalEnv + "; want off or a JSON object with list, key, least_entries and daily_files")
	}
	return c, nil
}

// audioRenewal keeps the staged copies of recordings whose save waits for a reason (sessionstore.AudioWait), so
// that the bucket does not remove them by age before the save can start. One replica does it at a time.
type audioRenewal struct {
	cfg     audioRenewalConfig
	store   *sessionstore.Store
	queue   *queue.Store
	admit   func(context.Context, string, sessionprivacy.PrepareCaptures, float64, func() error) error
	objects batchobjects.SessionObjects
	leads   func(context.Context) bool
	secret  func(context.Context, string) ([]byte, error)
	clock   clock.Clock
	audioRenewalMetrics

	// Only the one ticker uses these.
	list   renewallist.List
	readAt time.Time
	left   int // Copies this day may still renew.
}

type audioRenewalMetrics struct {
	on, waiting, ended, listAge, listEntries prometheus.Gauge
	listCheck                                *prometheus.GaugeVec
	files, passes                            *prometheus.CounterVec
}

func newAudioRenewalMetrics(registry *prometheus.Registry) audioRenewalMetrics {
	gauge := func(name, help string) prometheus.Gauge {
		g := prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_go_batch_audio_renewal_" + name, Help: help})
		registry.MustRegister(g)
		return g
	}
	m := audioRenewalMetrics{
		on:          gauge("on", "1 where the renewal of waiting staged audio is switched on."),
		waiting:     gauge("waiting", "Staged pieces that wait for their save for a stored reason. From the leader alone: use max."),
		ended:       gauge("ended", "Waiting pieces that are too old for another renewal and still have their copy. A person decides. Use max."),
		listAge:     gauge("list_age_seconds", "Age of the exclusion list in use, or of the last one read. Use max."),
		listEntries: gauge("list_entries", "Entries of the exclusion list in use, zero without one. Use max."),
		listCheck: prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "omi_go_batch_audio_renewal_list_info",
			Help: "1 for the exclusion list in use, by the start of its seal."}, []string{"check"}),
		files: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_audio_renewal_files_total",
			Help: "Copies due for renewal by outcome. A copy that is left as it is counts again on every pass."}, []string{"outcome"}),
		passes: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_audio_renewal_passes_total",
			Help: "Renewal passes: ok, list (no usable exclusion list, nothing renewed), limit (the daily limit is spent and copies are due) or error."}, []string{"outcome"}),
	}
	registry.MustRegister(m.listCheck, m.files, m.passes)
	for _, outcome := range []string{"renewed", "adopted", "excluded", "held", "gone", "refused", "settled", "error"} {
		m.files.WithLabelValues(outcome)
	}
	for _, outcome := range []string{"ok", "list", "limit", "error"} {
		m.passes.WithLabelValues(outcome)
	}
	return m
}

// openAudioRenewal leaves the renewal out while it is off, and then nothing reads the secrets.
func (s *sessionRuntime) openAudioRenewal(ctx context.Context, cfg audioRenewalConfig, registry *prometheus.Registry) error {
	metrics := newAudioRenewalMetrics(registry)
	if !cfg.on() {
		return nil
	}
	service, err := secretmanager.NewService(ctx)
	if err != nil {
		s.close()
		return errors.New("could not open the renewal list adapter")
	}
	metrics.on.Set(1)
	s.renewal = &audioRenewal{cfg: cfg, store: s.store, queue: s.gpu.queue, admit: s.privacy.AdmitPrepared, objects: s.purger.objects,
		leads: s.ages.leader.Acquire, secret: renewallist.Secrets{Service: service}.Read, clock: clock.System{}, audioRenewalMetrics: metrics}
	return nil
}

func (r *audioRenewal) pass(ctx context.Context) error {
	if !r.leads(ctx) {
		r.showList(renewallist.List{})
		r.listAge.Set(0)
		r.waiting.Set(0)
		r.ended.Set(0)
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, renewalPass)
	defer cancel()
	outcome, err := r.walk(ctx)
	r.passes.WithLabelValues(outcome).Inc()
	return err
}

// walk renews the copies that are due, oldest first, until the daily limit is spent.
func (r *audioRenewal) walk(ctx context.Context) (string, error) {
	now := r.clock.Now()
	waits, err := r.store.AudioWaits(ctx, now)
	if err != nil {
		return "error", err
	}
	r.waiting.Set(float64(waits.Pieces))
	r.ended.Set(float64(waits.Ended))
	r.left = r.cfg.DailyFiles - waits.Renewed
	var after sessionstore.WaitingPiece
	var failed error
	for {
		if err := r.readList(ctx); err != nil {
			slog.WarnContext(ctx, "go_session_audio_renewal", "outcome", "list", "cause", err.Error())
			return "list", errors.Join(failed, err)
		}
		page, err := r.store.WaitingAudio(ctx, now, after, renewalPage)
		if err != nil {
			return "error", errors.Join(failed, err)
		}
		spent, err := r.renewPage(ctx, page)
		failed = errors.Join(failed, err)
		switch {
		case spent:
			return "limit", failed
		case ctx.Err() != nil:
			return "error", errors.Join(failed, ctx.Err())
		case len(page) < renewalPage || !r.leads(ctx):
			return "ok", failed
		}
		after = page[len(page)-1]
	}
}

// renewPage reports whether the daily limit is spent and a copy that may be renewed is still due.
func (r *audioRenewal) renewPage(ctx context.Context, page []sessionstore.WaitingPiece) (spent bool, failed error) {
	for _, piece := range page {
		if r.list.Excludes(piece.UID) {
			r.files.WithLabelValues("excluded").Inc()
			continue
		}
		if r.left <= 0 {
			return true, failed
		}
		outcome, err := r.renew(ctx, piece)
		r.files.WithLabelValues(outcome).Inc()
		if outcome == "renewed" || outcome == "adopted" {
			r.left--
		}
		failed = errors.Join(failed, err)
	}
	return false, failed
}

// renew renews one copy. The owner's shared privacy lock is held from the last look at the piece until the new
// copy is recorded. A deletion that comes first refuses it, and one that comes later removes the copy it wrote.
func (r *audioRenewal) renew(ctx context.Context, p sessionstore.WaitingPiece) (string, error) {
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	var due, copied bool
	capture := []sessionprivacy.Capture{{Target: p.Conversation, ChunkKey: string(p.Key)}}
	prepare := func() ([]sessionprivacy.Capture, error) { return capture, nil }
	err := r.admit(ctx, p.UID, prepare, session.CaptureGap.Seconds(), func() error {
		return r.queue.Tenant(ctx, p.UID, func(scope *queue.Scope) (err error) {
			due, err = r.store.RenewWaiting(ctx, scope.Admitting(), p.Key, r.clock.Now(), func(a queue.Admitting, old session.ObjectRef) (fresh session.ObjectRef, err error) {
				fresh, copied, err = r.objects.Renew(ctx, a, p.Key, old)
				return fresh, err
			})
			return err
		})
	})
	switch {
	case errors.Is(err, queue.ErrErased):
		return "refused", nil
	case errors.Is(err, session.ErrCopyGone):
		return "gone", nil
	case errors.Is(err, batchobjects.ErrUnderHold):
		return "held", nil
	case err != nil:
		return "error", err
	case !due:
		return "settled", nil
	case copied:
		return "renewed", nil
	}
	return "adopted", nil
}

// readList leaves a list that may be used, or fails. A list that cannot be read again is given up at once.
func (r *audioRenewal) readList(ctx context.Context) error {
	now := r.clock.Now()
	if !r.readAt.IsZero() && now.Sub(r.readAt) < renewalListTerm && r.list.Fresh(now) == nil {
		r.listAge.Set(now.Sub(r.list.MadeAt).Seconds())
		return nil
	}
	r.readAt = time.Time{}
	r.showList(renewallist.List{})
	key, err := r.secret(ctx, r.cfg.Key)
	if err != nil {
		return err
	}
	payload, err := r.secret(ctx, r.cfg.List)
	if err != nil {
		return err
	}
	list, err := renewallist.Parse(key, payload, r.cfg.LeastEntries, now)
	if !list.MadeAt.IsZero() {
		r.listAge.Set(now.Sub(list.MadeAt).Seconds())
	}
	if err != nil {
		return err
	}
	r.readAt = now
	r.showList(list)
	return nil
}

// showList takes a list into use and shows which one it is. The zero list excludes everybody.
func (r *audioRenewal) showList(list renewallist.List) {
	r.list = list
	r.listEntries.Set(float64(list.Entries()))
	r.listCheck.Reset()
	if list.Check != "" {
		r.listCheck.WithLabelValues(list.Check).Set(1)
	}
}
