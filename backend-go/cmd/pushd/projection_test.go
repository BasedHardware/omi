package main

import (
	"context"
	"encoding/json"
	"maps"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type projectionGolden struct {
	AttemptMS int              `json:"attempt_ms"`
	Marker    map[string]any   `json:"marker"`
	Published map[string][]any `json:"published"`
	Wakes     []string         `json:"wakes"`
}

func projectionCases(t *testing.T) projectionGolden {
	t.Helper()
	data, err := os.ReadFile("testdata/projection.json")
	if err != nil {
		t.Fatal(err)
	}
	var g projectionGolden
	if err = json.Unmarshal(data, &g); err != nil || len(g.Wakes) != 2 {
		t.Fatalf("invalid projection trace: %v", err)
	}
	return g
}

type observedLearning struct {
	shadow
	wakes []string
}

func (o *observedLearning) ProjectionApplied(_ context.Context, uid, cid string) error {
	o.wakes = append(o.wakes, uid+"/"+cid)
	return nil
}

func TestSealWakesLearningOnlyWithPublishedAudio(t *testing.T) {
	golden := projectionCases(t)
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	learning := &observedLearning{}
	s := newServer(testConfig(), sinks{custody: e.ports, speaker: learning}, e.m, e.log)
	conn := connection{srv: s, params: pushd.Params{UID: "u", SampleRate: 16000}}
	ctx := t.Context()
	for _, cid := range []string{"pending", "refused", "ready"} {
		e.set(t, conversationRef(t, cid), map[string]any{"record_lane_owner": "batch_live_v1"})
		c := conn.openCustody(pushd.Settings{PrivateCloudSync: true})
		if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: cid}); err != nil {
			t.Fatal(err)
		}
		if err := c.audio(ctx, pushd.CustodyRun{ConversationID: cid, PCM: seconds(1)}); err != nil {
			t.Fatal(err)
		}
		c.tail(ctx)
		if cid != "pending" {
			fields := rowOf(t, e.raw, cid)
			fields["audio_files"] = golden.Published[cid]
			if cid == "refused" {
				fields["private_cloud_sync_enabled"] = false
			}
			e.set(t, conversationRef(t, cid), fields)
		}
		c.drain(ctx)
	}
	if err := s.drains.shutdown(ctx, time.Second); err != nil {
		t.Fatal(err)
	}
	if len(learning.wakes) != 1 || learning.wakes[0] != golden.Wakes[0] {
		t.Fatalf("learning wakes: %v", learning.wakes)
	}
}

func TestLearningSeesProjectionPublishedAfterSeal(t *testing.T) {
	golden := projectionCases(t)
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	learning := &observedLearning{}
	tokens, ok := e.ports.tokens.(recordStore)
	if !ok {
		t.Fatal("need record store")
	}
	check := make(chan time.Time, 1)
	tokens.Clock = projectionClock{Clock: tokens.Clock, check: check}
	e.ports.tokens = tokens
	s := newServer(testConfig(), sinks{custody: e.ports, speaker: learning}, e.m, e.log)
	conn := connection{srv: s, params: pushd.Params{UID: "u", SampleRate: 16000}}
	ctx := t.Context()
	e.set(t, conversationRef(t, "later"), map[string]any{"record_lane_owner": "batch_live_v1"})
	c := conn.openCustody(pushd.Settings{PrivateCloudSync: true})
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: "later"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "later", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	c.tail(ctx)
	c.drain(ctx)
	fields := rowOf(t, e.raw, "later")
	if fields["record_audio_closed"] != true {
		t.Fatal("seal did not commit")
	}
	fields["audio_files"] = golden.Published["later"]
	e.set(t, conversationRef(t, "later"), fields)
	check <- time.Now()
	deadline, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if !waitGroup(deadline, &s.drains.drainWork) {
		t.Fatal("projection observation did not finish")
	}
	if len(learning.wakes) != 1 || learning.wakes[0] != golden.Wakes[1] {
		t.Fatalf("late learning wakes: %v", learning.wakes)
	}
}

type projectionClock struct {
	clock.Clock
	check chan time.Time
}

func (p projectionClock) After(time.Duration) <-chan time.Time { return p.check }

type timedMarker struct {
	projectionDebt
	remaining time.Duration
}

func (m *timedMarker) Mark(ctx context.Context, uid string, cids []string) error {
	deadline, _ := ctx.Deadline()
	m.remaining = time.Until(deadline)
	return m.projectionDebt.Mark(ctx, uid, cids)
}

func TestPythonMarkerAttempt(t *testing.T) {
	golden := projectionCases(t)
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	timed := &timedMarker{projectionDebt: e.ports.debt}
	e.ports.debt = timed
	c := newCustodySession("u", false, e.ports, nil, e.m, e.log)
	c.owed["marker"] = true
	c.markDebt(t.Context())
	row := e.marker(t, "marker")
	if _, ok := row["requested_at"].(time.Time); !ok {
		t.Fatal("missing request timestamp")
	}
	delete(row, "requested_at")
	if !maps.Equal(row, golden.Marker) {
		t.Fatalf("marker %v, Python %v", row, golden.Marker)
	}
	if want := time.Duration(golden.AttemptMS) * time.Millisecond; timed.remaining > want || timed.remaining < want-100*time.Millisecond {
		t.Fatalf("marker deadline %v, Python %v", timed.remaining, want)
	}
}

type disconnectTokens struct {
	*fakeTokens
	conn   *connection
	during string
	seals  int
}

func (d *disconnectTokens) Clear(ctx context.Context, uid, cid, token string) error {
	if d.during == "clear" {
		d.conn.ended.Store(true)
	}
	return d.fakeTokens.Clear(ctx, uid, cid, token)
}

func (d *disconnectTokens) Seal(context.Context, string, string) (sealOutcome, pushdrecord.Projection, error) {
	d.seals++
	d.conn.ended.Store(true)
	return sealDone, pushdrecord.Projection{Ready: true, SealedAt: 1}, nil
}

func TestLiveScanYieldsToDrainOnDisconnect(t *testing.T) {
	for during, liveSeals := range map[string]int{"clear": 0, "seal": 1} {
		t.Run(during, func(t *testing.T) {
			f := newCustodyFixture()
			c := f.session(newMetrics())
			conn := &connection{custody: c}
			tokens := &disconnectTokens{fakeTokens: f.tokens, conn: conn, during: during}
			learning := &observedLearning{}
			c.tokens, c.speaker = tokens, learning
			c.begin(t.Context(), "a")
			c.requestClose("a")
			conn.scanCloses(t.Context())
			if tokens.seals != liveSeals || len(learning.wakes) != 0 || (c.pendingWake != "") != (during == "seal") {
				t.Fatalf("live seals=%d wakes=%v pending=%v", tokens.seals, learning.wakes, c.closeRequests)
			}
			registry := newDrainRegistry(c.m, c.log)
			registry.handoff(t.Context(), c)
			if err := registry.shutdown(t.Context(), time.Second); err != nil {
				t.Fatal(err)
			}
			if tokens.seals != 1 || len(learning.wakes) != 1 || len(c.closeRequests) != 0 {
				t.Fatalf("drain seals=%d wakes=%v pending=%v", tokens.seals, learning.wakes, c.closeRequests)
			}
		})
	}
}
