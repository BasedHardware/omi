package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

var pauseLimits = sessionConfig{pauseLoad: 3.4, resumeLoad: 3.1}

// loadMeter feeds an audioPause one reading a minute.
type loadMeter struct {
	*audioPause
	total time.Duration
	now   time.Time
}

func newLoadMeter() *loadMeter {
	return &loadMeter{audioPause: newAudioPause(prometheus.NewRegistry(), pauseLimits), now: time.Unix(1_000_000, 0)}
}

func (m *loadMeter) minutes(n int, load float64) {
	for range n {
		m.now = m.now.Add(time.Minute)
		m.total += time.Duration(load * float64(time.Minute))
		m.observe(m.total, nil, m.now)
	}
}

func (m *loadMeter) shown() int {
	series := make(chan prometheus.Metric, 2)
	m.load.Collect(series)
	return len(series)
}

func (m *loadMeter) want(t *testing.T, claims bool, reason string, since time.Time) {
	t.Helper()
	if got := m.claims(m.now); got != claims {
		t.Fatalf("claims = %t, want %t", got, claims)
	}
	for _, r := range []string{"busy", "unread"} {
		want := 0.0
		if r == reason {
			want = float64(since.Unix())
		}
		checkGauge(t, m.since.WithLabelValues(r), want)
	}
}

func quietPause(now time.Time) *audioPause {
	m := newLoadMeter()
	m.now = now.Add(-6 * time.Minute)
	m.minutes(6, 0)
	return m.audioPause
}

func TestAudioPause(t *testing.T) {
	m := newLoadMeter()
	m.want(t, false, "unread", m.now)
	start := m.now
	m.minutes(5, 1) // The first reading only starts the measurement, so these are four quiet minutes.
	m.want(t, false, "unread", start)
	m.minutes(1, 1)
	m.want(t, true, "", start)
	m.minutes(9, 3.3) // Between the limits a running saver goes on.
	m.want(t, true, "", start)
	m.minutes(1, 3.4)
	busy := m.now
	m.want(t, false, "busy", busy)
	checkGauge(t, m.load.WithLabelValues(), 3.4)
	m.minutes(9, 3.2) // Between the limits a paused one stays paused.
	m.want(t, false, "busy", busy)
	m.minutes(4, 3)
	m.minutes(1, 3.2)
	m.minutes(4, 3)
	m.want(t, false, "busy", busy)
	m.minutes(1, 3)
	m.want(t, true, "", busy)
}

func TestAudioPauseWithoutAReading(t *testing.T) {
	for name, lose := range map[string]func(*testing.T, *loadMeter){
		"failed": func(t *testing.T, m *loadMeter) {
			t.Helper()
			m.now = m.now.Add(time.Minute)
			m.observe(m.total, errors.New("gone"), m.now)
			checkGauge(t, m.since.WithLabelValues("unread"), float64(m.now.Unix())) // Without waiting for a claim.
		},
		"statistics reset": func(_ *testing.T, m *loadMeter) {
			m.total = 0
			m.minutes(1, 0)
		},
		"none for a while": func(_ *testing.T, m *loadMeter) { m.now = m.now.Add(audioPauseStale + time.Second) },
		"late": func(_ *testing.T, m *loadMeter) {
			m.now = m.now.Add(10 * time.Minute)
			m.minutes(1, 0)
		},
	} {
		t.Run(name, func(t *testing.T) {
			m := newLoadMeter()
			m.minutes(6, 1)
			m.want(t, true, "", m.now)
			lose(t, m)
			lost := m.now
			m.want(t, false, "unread", lost)
			if m.shown() != 0 {
				t.Fatal("an old load is still shown")
			}
			m.minutes(4, 1)
			m.want(t, false, "unread", lost)
			m.minutes(2, 1)
			m.want(t, true, "", lost)
			lose(t, m)
			lost = m.now
			m.want(t, false, "unread", lost)
			m.minutes(3, 3.2) // Readings are back, and the load is not low enough: that is the reason now.
			m.want(t, false, "busy", lost)
		})
	}
}

func TestLoadIsShownWithoutASaver(t *testing.T) {
	m := newLoadMeter()
	m.limit, m.resume = 0, 0
	if m.shown() != 0 {
		t.Fatal("a load is shown before the first reading")
	}
	m.minutes(3, 2)
	m.want(t, false, "", m.now)
	checkGauge(t, m.load.WithLabelValues(), 2)
	m.observe(m.total, errors.New("gone"), m.now.Add(time.Minute))
	if m.shown() != 0 {
		t.Fatal("a failed reading leaves the old load")
	}
	m.want(t, false, "", m.now) // Without a saver there is no pause, so its alert stays quiet.
}

func TestTheLimitsAtTheirEdges(t *testing.T) {
	m := newLoadMeter()
	m.minutes(1, 3.1)
	start := m.now
	m.minutes(8, 3.1) // The lower limit itself is not low enough.
	m.want(t, false, "busy", start)
	m.minutes(6, 3.05)
	m.want(t, true, "", m.now)
	m.now = m.now.Add(3 * time.Minute) // Three minutes old is still a reading, a second more is not.
	m.want(t, true, "", m.now)
	m.now = m.now.Add(time.Second)
	m.want(t, false, "unread", m.now)

	twice := newLoadMeter()
	twice.minutes(6, 1)
	twice.observe(twice.total+time.Second, nil, twice.now) // Two readings at one time say nothing about a load.
	twice.want(t, false, "unread", twice.now)
}

func TestAPauseKeepsEveryPlace(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.seed("owner", "bss_b", "conv-b", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_a'", f.now.Add(-time.Hour))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_b'", f.now.Add(-time.Minute))
	m := newLoadMeter()
	m.now = f.now.Add(-7 * time.Minute)
	m.minutes(6, 1)
	m.minutes(1, 4)
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, pullAudio: true, pause: m.audioPause, saverKey: []byte(strings.Repeat("s", 32))}
	mux := http.NewServeMux()
	s.mount(mux)
	take := func() []string {
		t.Helper()
		w := audioRequest(mux, s.saverKey, "POST", sessionAudioClaimPath, ":"+strconv.FormatInt(f.now.Unix()+30, 10), `{"limit":2}`)
		var reply struct {
			Sessions []struct {
				Session string `json:"session"`
			} `json:"sessions"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil || w.Code != http.StatusOK || reply.Sessions == nil {
			t.Fatal(w.Code, w.Body.String(), err)
		}
		ids := make([]string, len(reply.Sessions))
		for i, claimed := range reply.Sessions {
			ids[i] = claimed.Session
		}
		return ids
	}
	before := *f.slot()
	if got := take(); len(got) != 0 || !f.slot().Equal(before) {
		t.Fatalf("paused: claimed %v, owed since %v, want %v", got, f.slot(), before)
	}
	// A session that was already taken is still listed and finished.
	f.settle("saved", true, f.unsaved()...)
	if f.slot() != nil {
		t.Fatal("a pause kept a saved session open")
	}
	m.now = f.now.Add(-5 * time.Minute)
	m.observe(m.total, nil, m.now)
	m.quiet = m.now
	m.minutes(5, 1)
	if got := take(); len(got) != 1 || got[0] != "bss_b" {
		t.Fatalf("after the pause: claimed %v, want bss_b", got)
	}
}

func TestWatchLoad(t *testing.T) {
	f := newSessionAudioFixture(t)
	runtime := &sessionRuntime{store: f.s, pause: newAudioPause(prometheus.NewRegistry(), pauseLimits)}
	if err := runtime.watchLoad(t.Context()); err != nil || runtime.pause.read.IsZero() || runtime.pause.total <= 0 {
		t.Fatalf("read %v at %v: %v", runtime.pause.total, runtime.pause.read, err)
	}
	f.pool.Close()
	if err := runtime.watchLoad(t.Context()); err == nil || !runtime.pause.read.IsZero() {
		t.Fatalf("a failed reading counts: %v at %v", err, runtime.pause.read)
	}
}

// The worker itself starts the readings and goes on with them, while claims are asked for from another goroutine.
func TestTheWorkerReadsTheLoadAgainAndAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	pause := newAudioPause(prometheus.NewRegistry(), pauseLimits)
	if pause.every != time.Minute {
		t.Fatalf("a reading every %v, want one a minute", pause.every)
	}
	pause.every = time.Millisecond
	runtime := &sessionRuntime{store: f.s, pause: pause}
	ctx, stop := context.WithCancel(t.Context())
	done := make(chan struct{})
	go func() {
		defer close(done)
		runtime.run(ctx, slog.New(slog.DiscardHandler))
	}()
	last := func() time.Time {
		pause.mu.Lock()
		defer pause.mu.Unlock()
		return pause.read
	}
	var first time.Time
	for deadline := time.Now().Add(20 * time.Second); ; time.Sleep(time.Millisecond) {
		pause.claims(time.Now())
		if read := last(); first.IsZero() {
			first = read
		} else if read.After(first) {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("no second reading, the first was at %v", first)
		}
	}
	stop()
	<-done
}
