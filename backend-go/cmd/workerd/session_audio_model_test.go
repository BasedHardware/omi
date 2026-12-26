package main

import (
	"context"
	"errors"
	"maps"
	"math/rand/v2"
	"os"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// Each byte chooses a claim, publication, save or sweep. Go minimizes
// failing programs and records the resulting input for ordinary go test.
func FuzzAudioClaims(f *testing.F) {
	f.Add([]byte{0, 130, 1, 0, 2, 4, 1, 0, 3, 5, 6, 7, 6})
	f.Add([]byte{6, 0, 5, 14, 22, 6, 4, 3, 7, 6})
	for seed := range uint64(2) {
		rng := rand.New(rand.NewPCG(seed, 33))
		trace := make([]byte, 24)
		for i := range trace {
			trace[i] = byte(rng.IntN(256))
		}
		f.Add(trace)
	}
	f.Fuzz(func(t *testing.T, trace []byte) {
		if len(trace) == 0 || len(trace) > 48 {
			return
		}
		t.Logf("seed=%x", trace)
		ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
		defer cancel()
		m := newAudioModel(t)
		for _, op := range trace {
			m.step(ctx, op)
			m.check()
		}
		// Recover from the last crashed saver and let every deferred cleanup finish.
		m.expire()
		m.claim(ctx)
		m.save(true, 0)
		m.cancelUpload()
		m.purge(ctx, 0)
		m.check()
		if m.f.slot() != nil || len(m.needed) != 0 {
			t.Fatal("unfinished save")
		}
		for key := range m.due {
			if _, err := m.files.Stat(key); !errors.Is(err, os.ErrNotExist) {
				t.Fatalf("staging remains %s: %v", key, err)
			}
		}
	})
}

type audioModel struct {
	f                   sessionAudioFixture
	privacy             sessionprivacy.Store
	files               *os.Root
	needed, saved, due  map[string]bool
	retry               time.Time
	published, switched bool
}

func newAudioModel(t *testing.T) *audioModel {
	t.Helper()
	f := newSessionAudioFixture(t)
	f.s.AudioPull = true
	f.seed("owner", "bss_a", "conv-a", 3)
	root, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := root.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	m := &audioModel{
		f: f, files: root, privacy: sessionprivacy.New(f.pool), retry: f.now,
		needed: map[string]bool{}, saved: map[string]bool{}, due: map[string]bool{},
	}
	rows, err := f.pool.Query(t.Context(), "SELECT chunk_key FROM session_chunks ORDER BY chunk_key")
	if err != nil {
		t.Fatal(err)
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil || len(keys) != 3 {
		t.Fatalf("seed: %v %v", keys, err)
	}
	for _, key := range keys {
		m.stage(key)
		m.needed[key] = true
	}
	// A cancelled multipart upload shares one object with a second upload,
	// one with a pending transcription, and one with a published session.
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation)
 VALUES ('owner','pending','bss_a',200,202,'pending','gpu','gs://bucket/pending',7)`)
	f.exec(`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,cancelled,keys)
 VALUES ('owner',repeat('x',64),1,'x',true,ARRAY['shared','pending',$1::text]),
 ('owner',repeat('y',64),1,'y',false,ARRAY['shared'])`, keys[0])
	f.exec(`INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload)
 SELECT uid,content_id,epoch,unnest(keys),'{}' FROM session_external_receipts`)
	m.stage("pending")
	m.stage("shared")
	f.publish("bss_a", 4)
	return m
}

func (m *audioModel) stage(key string) {
	if err := m.files.WriteFile(key, []byte(key), 0600); err != nil {
		m.f.t.Fatal(err)
	}
}

func (m *audioModel) step(ctx context.Context, op byte) {
	f := m.f
	switch op % 8 {
	case 0:
		m.claim(ctx)
	case 1:
		m.expire()
	case 2, 3:
		if m.retry.Equal(f.now) {
			m.claim(ctx)
		}
		m.save(op%8 == 3, int(op>>3))
	case 4:
		if !m.published {
			key := f.add(300, 5)
			m.stage(key)
			m.needed[key] = true
			f.publish("bss_a", 5)
			if m.retry.IsZero() {
				m.retry = f.now
			}
			m.published = true
		}
	case 5:
		if !m.switched {
			for i, off := range []bool{true, false} {
				notice := sessionprivacy.Notice{UID: "owner", Revision: time.Unix(int64(100+i), 0), PurgeStaging: off}
				if err := m.privacy.Apply(ctx, notice); err != nil {
					f.t.Fatal(err)
				}
			}
			maps.Copy(m.due, m.needed)
			maps.Copy(m.due, m.saved)
			clear(m.needed)
			m.switched = true
		}
	case 6:
		m.purge(ctx, op>>3)
	case 7:
		m.cancelUpload()
	}
}

func (m *audioModel) cancelUpload() {
	m.f.exec("UPDATE session_external_receipts SET cancelled=true WHERE handle='y'")
	m.due["shared"] = true
}

func (m *audioModel) expire() {
	if !m.retry.IsZero() {
		m.f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE audio_retry_at IS NOT NULL", m.f.now)
		m.retry = m.f.now
	}
}

func (m *audioModel) claim(ctx context.Context) {
	var wg sync.WaitGroup
	targets := make(chan sessionstore.AudioTarget, 3)
	for range cap(targets) {
		wg.Go(func() {
			got, err := m.f.s.ClaimAudio(ctx, m.f.now, 1)
			if err != nil {
				m.f.t.Error(err)
				return
			}
			if len(got) > 1 {
				m.f.t.Errorf("limit: %v", got)
				return
			}
			if len(got) == 1 {
				targets <- got[0]
			}
		})
	}
	wg.Wait()
	if !m.retry.IsZero() && !m.retry.After(m.f.now) {
		if len(targets) != 1 {
			m.f.t.Fatalf("got %d claims", len(targets))
		}
		if target := <-targets; target.UID != "owner" || target.ID != "bss_a" {
			m.f.t.Fatalf("wrong claim: %+v", target)
		}
		m.retry = m.f.now.Add(sessionstore.AudioRetry)
	} else if len(targets) != 0 {
		m.f.t.Fatal("claimed early")
	}
}

func (m *audioModel) save(finish bool, choice int) {
	if m.retry.IsZero() {
		return
	}
	keys := slices.Sorted(maps.Keys(m.needed))
	if len(keys) > 0 && (!finish || choice != 0) {
		key := keys[choice%len(keys)]
		keys = []string{key}
	}
	for _, key := range keys {
		data, err := m.files.ReadFile(key)
		if err != nil {
			m.f.t.Fatal(err)
		}
		if !m.saved[key] {
			if err = m.files.WriteFile("saved-"+key, data, 0600); err != nil {
				m.f.t.Fatal(err)
			}
			m.saved[key] = true
		}
	}
	if choice&16 != 0 {
		return
	} // Saver crashed after the copy, before acknowledgement.
	for _, key := range keys {
		delete(m.needed, key)
	}
	m.f.settle("saved", finish, keys...)
	if finish {
		m.retry = time.Time{}
		if len(m.needed) > 0 {
			m.retry = m.f.now
		}
	}
}

func (m *audioModel) purge(ctx context.Context, mode byte) {
	f := m.f
	expire := func() {
		f.exec("UPDATE session_external_parts SET retry_at=now() WHERE retry_at IS NOT NULL")
		f.exec("UPDATE session_chunks SET staging_purge_at=now() WHERE staging_purge_at IS NOT NULL")
	}
	expire()
	e := sessionprivacy.Eraser{Begin: noHold, Remove: func(_ context.Context, uid, key string) error {
		if mode%3 == 1 || uid != "owner" || !m.due[key] || m.needed[key] {
			f.t.Errorf("unexpected removal %s/%s", uid, key)
			return sessionprivacy.ErrStorage
		}
		if mode%3 == 2 {
			return sessionprivacy.ErrStorage
		}
		return m.files.Remove(key)
	}}
	if mode%3 == 1 {
		e.Begin = func(context.Context, string) (bool, func(context.Context) error, error) { return true, nil, nil }
	}
	var wg sync.WaitGroup
	for range 3 {
		wg.Go(func() {
			_, err := m.privacy.Purge(ctx, e)
			if err != nil && (mode%3 != 2 || !errors.Is(err, sessionprivacy.ErrStorage)) {
				f.t.Error(err)
			}
		})
	}
	wg.Wait()
	if mode == 0 {
		expire()
		if err := m.privacy.PurgeDue(ctx, e); err != nil {
			f.t.Fatal(err)
		}
	}
}

func (m *audioModel) check() {
	f := m.f
	if slot := f.slot(); (slot == nil) != m.retry.IsZero() || slot != nil && !slot.Equal(m.retry) {
		f.t.Fatalf("slot %v, want %v", slot, m.retry)
	}
	if got, want := f.unsaved(), slices.Sorted(maps.Keys(m.needed)); !slices.Equal(got, want) {
		f.t.Fatalf("unsaved %v want %v", got, want)
	}
	check := func(name, key string) {
		if data, err := m.files.ReadFile(name); err != nil || string(data) != key {
			f.t.Fatalf("piece %s: %q %v", name, data, err)
		}
	}
	check("pending", "pending")
	if !m.due["shared"] {
		check("shared", "shared")
	}
	for key := range m.needed {
		check(key, key)
	}
	for key := range m.saved {
		check("saved-"+key, key)
	}
}
