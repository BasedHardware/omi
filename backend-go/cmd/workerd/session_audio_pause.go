package main

import (
	"context"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

const (
	// The database must be quiet this long before the saver may claim again.
	audioPauseQuiet = 5 * time.Minute
	// Readings come once a minute. Without one for this long nobody knows how busy the database is.
	audioPauseStale = 3 * time.Minute
)

// audioPause stops the saver from claiming while the database is busy. The measure is the number of statements that ran
// at the same time, on average between two readings. A refused claim changes no row, so every session keeps its place.
//
// It starts paused, and pauses when it has no reading: a session that waits loses nothing while its staged audio exists,
// and a claim adds work to a database that may already be unable to answer.
type audioPause struct {
	limit, resume float64
	every         time.Duration        // Between two readings.
	load          *prometheus.GaugeVec // No series without a reading: an old value would pass for the load of today.
	since         *prometheus.GaugeVec

	mu     sync.Mutex
	total  time.Duration
	read   time.Time // When total was read. Zero without a reading.
	quiet  time.Time // The load is below resume since then. Zero if it is not.
	paused time.Time // Since when. Zero if not paused.
}

func newAudioPause(registry *prometheus.Registry, cfg sessionConfig) *audioPause {
	p := &audioPause{limit: cfg.pauseLoad, resume: cfg.resumeLoad, every: time.Minute, load: prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_go_batch_database_running_statements",
		Help: "Statements running at the same time on the database server, averaged over the last minute, waits included. Every replica measures all of them: use max. Absent without a reading.",
	}, nil), since: prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_go_batch_session_audio_claims_paused_since_seconds",
		Help: "Unix time since which this replica gives the saver no new sessions, by reason: busy (the database) or unread (no reading of it yet). 0 while it does.",
	}, []string{"reason"})}
	registry.MustRegister(p.load, p.since)
	p.show("")
	return p
}

// observe takes one reading of the time that statements have run in all.
func (p *audioPause) observe(total time.Duration, err error, now time.Time) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if err != nil {
		p.read = time.Time{}
		p.pause("unread", now)
		return
	}
	last, before := p.read, p.total
	p.read, p.total = now, total
	if total < before || !now.After(last) || now.Sub(last) > audioPauseStale {
		p.pause("unread", now)
		return
	}
	load := float64(total-before) / float64(now.Sub(last))
	p.load.WithLabelValues().Set(load)
	switch {
	case load >= p.limit:
		p.pause("busy", now)
	case load >= p.resume:
		p.quiet = time.Time{}
		if !p.paused.IsZero() {
			p.show("busy")
		}
	case p.quiet.IsZero():
		p.quiet = last
	}
	if !p.quiet.IsZero() && now.Sub(p.quiet) >= audioPauseQuiet {
		p.paused = time.Time{}
		p.show("")
	}
}

// claims reports whether the saver may take sessions now.
func (p *audioPause) claims(now time.Time) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if now.Sub(p.read) > audioPauseStale {
		p.pause("unread", now)
	}
	return p.limit > 0 && p.paused.IsZero()
}

func (p *audioPause) pause(reason string, now time.Time) {
	p.quiet = time.Time{}
	if reason == "unread" {
		p.load.Reset()
	}
	if p.limit == 0 {
		return // Without limits there is no saver to pause, only the load to show.
	}
	if p.paused.IsZero() {
		p.paused = now
	}
	p.show(reason)
}

func (p *audioPause) show(reason string) {
	for _, r := range []string{"busy", "unread"} {
		since := 0.0
		if r == reason {
			since = float64(p.paused.Unix())
		}
		p.since.WithLabelValues(r).Set(since)
	}
}

// watchLoad reads how busy the database is.
func (s *sessionRuntime) watchLoad(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	total, err := s.store.StatementTime(ctx)
	s.pause.observe(total, err, time.Now())
	return err
}
