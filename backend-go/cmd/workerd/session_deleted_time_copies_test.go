package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"testing/synctest"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ageRule is a bucket that knows the generation of each copy and forgets what an erasure took.
type ageRule struct {
	mu     sync.Mutex
	copies map[string]int64
	writes int
	broken string // a part of a name whose copies fail
}

func (b *ageRule) serve(t *testing.T, codec crypt.Codec) batchobjects.SessionObjects {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b.mu.Lock()
		defer b.mu.Unlock()
		name := r.URL.Query().Get("name")
		if r.Method == http.MethodGet {
			_, name, _ = strings.Cut(r.URL.Path, "/o/")
		} else if name == "" { // the name is in the body of a multipart upload
			raw, err := io.ReadAll(r.Body)
			if err != nil {
				t.Error(err)
			}
			for known := range b.copies {
				if strings.Contains(string(raw), known) {
					name = known
				}
			}
		}
		generation := b.copies[name]
		switch {
		case b.broken != "" && strings.Contains(name, b.broken):
			http.Error(w, "down", http.StatusServiceUnavailable)
			return
		case generation == 0:
			http.Error(w, "No such object", http.StatusNotFound)
			return
		case r.Method == http.MethodPost:
			if r.URL.Query().Get("ifGenerationMatch") != strconv.FormatInt(generation, 10) {
				http.Error(w, "generation", http.StatusPreconditionFailed)
				return
			}
			b.writes++
			generation = time.Now().UnixMicro()
			b.copies[name] = generation
		case r.URL.Query().Get("alt") == "media":
			parts := strings.Split(name, "/")
			body, err := codec.Seal("owner", []byte("audio:"+parts[len(parts)-2]+":clip"))
			if err != nil {
				t.Error(err)
			}
			if _, err = io.WriteString(w, body); err != nil {
				t.Error(err)
			}
			return
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err := fmt.Fprintf(w, `{"generation":"%d"}`, generation); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "test", Codec: codec}
}

// A vendor refusal may write the only review row before any GPU or publication check.
func TestDeletedTimeVendorListsCopyAge(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	written := time.Now().Add(-6*24*time.Hour - 23*time.Hour).UnixMicro()
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET object_generation=$1", written); err != nil {
		t.Fatal(err)
	}
	deleted := f.deletedTime()
	deleted.everything()
	f.tenant(func(a queue.Admitting) error {
		if f.gpu.store.CheckVendorDeletion(t.Context(), a, handoverKey(), "") == nil {
			t.Error("vendor received a held piece")
		}
		return nil
	})
	rows := deleted.listed()
	if len(rows) != 1 {
		t.Fatalf("got %d review rows", len(rows))
	}
	if at, ok := rows[0]["stored_at"].(time.Time); !ok || at.UnixMicro() != written {
		t.Fatal("vendor hold omitted the original copy time")
	}
}

// The bucket deletes a copy by its age. While a person decides, the copy of every piece that waits is written anew: of one
// that waits before the GPU and of one whose words wait. Everybody else's copies, and what is about to be erased, stay.
func TestDeletedTimeKeepsTheCopyOfWhatWaits(t *testing.T) {
	f := newHandoverFixture(t)
	deleted := f.deletedTime()
	old, young := time.Now().Add(-6*24*time.Hour-23*time.Hour).UnixMicro(), time.Now().Add(-time.Hour).UnixMicro()
	bucket := &ageRule{copies: map[string]int64{}}
	f.gpu.objects = bucket.serve(t, crypt.New(strings.Repeat("a", 32)))
	runtime := &sessionRuntime{gpu: f.gpu, store: f.gpu.store}
	pieces := []struct {
		at      float64
		copy    int64
		change  string
		renewed bool
	}{
		{100, old, "", true},
		{200, old, "state='complete',result='{}'::jsonb,result_revision=0", true},
		{300, young, "", false},
		{400, old, "allowance_deadline=now()+interval '1 day'", false},
		{500, old, "staging_purge_at=now()", false},
		{600, old, "state='failed'", false},
		{700, old, "state='complete',result='{}'::jsonb,result_revision=1", false},
	}
	name := func(key session.IdempotencyKey) string {
		return strings.TrimPrefix(handoverURI("owner", key), "gs://fixture/")
	}
	for _, p := range pieces {
		key := parkedKey(p.at)
		bucket.copies[name(key)] = p.copy
		f.tenant(func(a queue.Admitting) error {
			_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: key, CaptureStart: p.at, CaptureEnd: p.at + 10,
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: handoverURI("owner", key), Generation: p.copy},
				Metadata: json.RawMessage(`{"engine_epoch":1,"client_device_id":"ios_1"}`)})
			return err
		})
		if p.change != "" {
			if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET "+p.change+" WHERE chunk_key=$1", key); err != nil {
				t.Fatal(err)
			}
		}
	}
	f.exec("UPDATE sessions SET revision=1,flushed=1,dirty_since=NULL")
	// Nobody has a deleted time yet.
	deleted.set(nil)
	if err := runtime.renewDeletedTimeCopies(t.Context()); err != nil || bucket.writes != 0 {
		t.Fatalf("%v, %d copies written for nobody", err, bucket.writes)
	}
	deleted.everything()
	bucket.broken = string(parkedKey(100))
	if err := runtime.renewDeletedTimeCopies(t.Context()); err == nil || bucket.writes != 1 {
		t.Fatalf("%v: one copy that fails kept another from being renewed", err)
	}
	bucket.broken = ""
	for range 2 {
		if err := runtime.renewDeletedTimeCopies(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	if bucket.writes != 2 {
		t.Fatalf("%d copies written", bucket.writes)
	}
	generation := func(key session.IdempotencyKey) (row int64) {
		if err := f.pool.QueryRow(t.Context(), "SELECT object_generation FROM session_chunks WHERE chunk_key=$1", key).Scan(&row); err != nil {
			t.Fatal(err)
		}
		return row
	}
	for _, p := range pieces {
		key := parkedKey(p.at)
		if row := generation(key); row != bucket.copies[name(key)] || (row != p.copy) != p.renewed {
			t.Errorf("%v: the row names %d, the bucket has %d, before %d", p.at, row, bucket.copies[name(key)], p.copy)
		}
	}
	// A worker that died after the write left the row behind. The next pass heals it without another write.
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET object_generation=$1 WHERE chunk_key=$2", old, parkedKey(100)); err != nil {
		t.Fatal(err)
	}
	if err := runtime.renewDeletedTimeCopies(t.Context()); err != nil || bucket.writes != 2 || generation(parkedKey(100)) != bucket.copies[name(parkedKey(100))] {
		t.Fatalf("%v, %d writes, row %d", err, bucket.writes, generation(parkedKey(100)))
	}
	// A person sees since when the copy is there.
	f.exec("UPDATE session_chunks SET ready_at=now() WHERE state='pending'")
	f.pull()
	var seen bool
	for _, row := range deleted.listed() {
		at, ok := row["stored_at"].(time.Time)
		seen = seen || ok && time.Since(at) < time.Minute
	}
	if !seen {
		t.Fatalf("listed: %v", deleted.listed())
	}
	// After an erasure nothing is written again.
	delete(bucket.copies, name(parkedKey(100)))
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET object_generation=$1 WHERE chunk_key=$2", old, parkedKey(100)); err != nil {
		t.Fatal(err)
	}
	if err := runtime.renewDeletedTimeCopies(t.Context()); !errors.Is(err, session.ErrCopyGone) || bucket.writes != 2 || bucket.copies[name(parkedKey(100))] != 0 {
		t.Fatalf("%v, %d writes", err, bucket.writes)
	}
}

type renewalClock struct {
	sessionstore.DeletedTimes
	calls int
}

func (c *renewalClock) DeletedTimeOwners() []string { c.calls++; return nil }

func TestDeletedTimeRenewalInterval(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		probe := &renewalClock{}
		runtime := &sessionRuntime{store: &sessionstore.Store{DeletedTimes: probe}}
		ctx, cancel := context.WithCancel(t.Context())
		var group sync.WaitGroup
		runtime.startDeletedTimeCopies(ctx, slog.Default(), &group)
		synctest.Wait()
		time.Sleep(5 * time.Minute)
		synctest.Wait()
		cancel()
		group.Wait()
		if probe.calls != 1 {
			t.Fatalf("renewal passes in five minutes: %d", probe.calls)
		}
	})
}

func TestDeletedTimeFinalTryWaits(t *testing.T) {
	for _, phase := range []string{"before", "reopened", "unreadable", "unreadable_reopened"} {
		t.Run(phase, func(t *testing.T) {
			f := twoErrors(t)
			d := f.deletedTime()
			f.exec("UPDATE session_chunks SET object_generation=(extract(epoch FROM statement_timestamp()-interval '25 hours')*1000000)::bigint")
			reopened := strings.HasSuffix(phase, "reopened")
			if reopened {
				f.retryDue()
				f.want(session.Pending, session.Modulate)
			}
			unreadable := strings.HasPrefix(phase, "unreadable")
			if unreadable {
				d.set(map[string]any{"spans": "invalid"})
			} else {
				d.everything()
			}
			f.retryDue()
			v := &countingVendor{words: heardWords()}
			f.vendor(session.Modulate, v)
			var retry bool
			if err := f.pool.QueryRow(t.Context(), `SELECT ready_at>now() AND
            (state='failed' AND metadata ? 'second_error_due' OR state='pending' AND attempts=0 AND metadata->>'vendor_resend'='second_error')
            FROM session_chunks`).Scan(&retry); err != nil || !retry {
				t.Fatalf("missing retry: %v", err)
			}
			rows := d.listed()
			if v.sends != 0 || len(rows) != 1 || rows[0]["stored_at"] == nil || unreadable && rows[0]["reason"] != "account_unreadable" {
				t.Fatalf("sent %d, review rows %d", v.sends, len(rows))
			}
			f.tenant(func(a queue.Admitting) error {
				copies, e := f.gpu.store.WaitingCopies(t.Context(), a, session.Chunk{})
				if len(copies) != 1 {
					t.Errorf("renewable copies: %d", len(copies))
				}
				return e
			})
			d.set(nil)
			f.exec("UPDATE session_chunks SET ready_at=now()-interval '1 second'")
			f.retryDue()
			f.vendor(session.Modulate, v)
			if v.sends != 1 {
				t.Fatalf("sent after lift: %d", v.sends)
			}
		})
	}
}

func TestDeletedTimeRenewalContinuesPastFailures(t *testing.T) {
	f := newHandoverFixture(t)
	f.deletedTime().everything()
	old := time.Now().Add(-25 * time.Hour).UnixMicro()
	bucket := &ageRule{copies: map[string]int64{}}
	f.gpu.objects = bucket.serve(t, crypt.New(strings.Repeat("a", 32)))
	runtime := &sessionRuntime{gpu: f.gpu, store: f.gpu.store}
	f.tenant(func(a queue.Admitting) error {
		for i := range 201 {
			at := 100.0 + float64(i)*15
			key := parkedKey(at)
			ref := session.ObjectRef{URI: handoverURI("owner", key), Generation: old}
			if i == 200 {
				ref.Generation++
				bucket.copies[strings.TrimPrefix(ref.URI, "gs://fixture/")] = ref.Generation
			}
			_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: key, CaptureStart: at, CaptureEnd: at + 10, State: session.Pending, Route: session.GPU, Object: ref, Metadata: json.RawMessage(`{"engine_epoch":1,"client_device_id":"ios_1"}`)})
			if err != nil {
				return err
			}
		}
		first, err := f.gpu.store.WaitingCopies(t.Context(), a, session.Chunk{})
		if len(first) != 200 {
			t.Errorf("first page has %d copies", len(first))
		}
		return err
	})
	if err := runtime.renewDeletedTimeCopies(t.Context()); !errors.Is(err, session.ErrCopyGone) || bucket.writes != 1 {
		t.Fatalf("renewals after the first page of failures: %d", bucket.writes)
	}
}
