package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorResultUsesAcousticSpeechSeconds(t *testing.T) {
	spans := []session.SpeechSpan{{Start: .25, End: .75}, {Start: 1, End: 2}}
	seconds, err := session.SpeechLength(spans, 3)
	if err != nil {
		t.Fatal(err)
	}
	result, err := vendorResult(speech.Transcript{Utterances: []speech.Utterance{
		{Text: "word", Start: .3, End: .4, Speaker: "SPEAKER_00"},
	}}, 3, seconds, spans, "modulate")
	if err != nil || !result.Paid || result.SpeechSeconds != 1.5 {
		t.Fatalf("vendor settlement: %+v %v", result, err)
	}
	var wire struct {
		Recovery int                  `json:"recovery_version"`
		Spans    []session.SpeechSpan `json:"speech_spans"`
	}
	if err := json.Unmarshal(result.Payload, &wire); err != nil || wire.Recovery != 1 || len(wire.Spans) != 2 {
		t.Fatalf("vendor material: %+v %v", wire, err)
	}
}

func TestVendorResultForAWholeChunkOfSpeechCanBePublished(t *testing.T) {
	// Epoch clocks lose precision, so measured speech can pass the audio's end.
	c := session.Chunk{CaptureStart: 1_790_000_000.1, CaptureEnd: 1_790_000_030.1}
	duration := c.CaptureEnd - c.CaptureStart
	spans := []session.SpeechSpan{{End: duration + .00005}}
	seconds, err := session.SpeechLength(spans, duration)
	if err != nil || seconds <= duration {
		t.Fatalf("speech = %v of %v: %v", seconds, duration, err)
	}
	result, err := vendorResult(speech.Transcript{Utterances: []speech.Utterance{
		{Text: "word", Start: 0, End: 30, Speaker: "SPEAKER_00"},
	}}, duration, seconds, spans, "soniox")
	if err != nil || result.SpeechSeconds != duration {
		t.Fatalf("speech total: %+v %v", result, err)
	}
	if err = publishable(c, result); err != nil {
		t.Fatal(err)
	}
}

func TestSettlementRefusesWhatPublicationCannotRead(t *testing.T) {
	c := session.Chunk{CaptureStart: 100, CaptureEnd: 102}
	for _, words := range []string{
		`{"word":"late","timestamp":[1,3]}`,
		`{"word":" ","timestamp":[0,1]}`,
		`{"word":"b","timestamp":[1,2]},{"word":"a","timestamp":[0,1]}`,
	} {
		result := session.Result{SpeechSeconds: 1, Payload: []byte(`{"audio_seconds":2,"speech_seconds":1,"words":[` + words + `]}`)}
		if err := publishable(c, result); !errors.Is(err, session.ErrInvalid) {
			t.Errorf("accepted %s: %v", words, err)
		}
	}
	if err := publishable(c, session.Result{}); err != nil {
		t.Fatalf("silence: %v", err)
	}
}

func TestVendorSettlementRacesExpiry(t *testing.T) {
	for _, tc := range []struct {
		name    string
		route   session.Route
		elapsed time.Duration
	}{
		{"slow modulate", session.Modulate, vendorTimeout},
		{"slow soniox", session.Soniox, vendorTimeout},
		{"expired", session.Modulate, vendorLease + time.Second},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, lease: time.Minute}
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				c := admitPrivacyTestChunk(t, store, a, 100, tc.route)
				leases, claimErr := gpu.claimVendor(ctx, tc.route)
				if claimErr != nil || len(leases) != 1 {
					t.Fatalf("claim: %v %v", leases, claimErr)
				}
				token := leases[0].Reservation()
				for _, want := range []bool{true, false} {
					if grant, err := store.Authorize(ctx, a, c.Key, token); err != nil || grant != want {
						t.Fatalf("grant %t, want %t: %v", grant, want, err)
					}
				}
				if _, err := pool.Exec(ctx, "UPDATE session_chunks SET lease_until=lease_until-$1::bigint*interval '1 microsecond' WHERE chunk_key=$2", tc.elapsed.Microseconds(), c.Key); err != nil {
					return err
				}
				if tc.elapsed == vendorTimeout {
					if err := store.ExpireAuthorized(ctx, sessionstore.DefaultMaxAttempts); err != nil {
						return err
					}
				}
				swept := make(chan error, 1)
				go func() { swept <- store.ExpireAuthorized(ctx, sessionstore.DefaultMaxAttempts) }()
				result := session.Result{Paid: true, SpeechSeconds: 1, Payload: []byte(`{"speech_seconds":1}`)}
				won, settleErr := store.Settle(ctx, a, c.Key, token, result)
				if errors.Is(settleErr, session.ErrLease) {
					settleErr = nil // The sweep already gave the chunk to the other vendor.
				}
				if sweepErr := <-swept; settleErr != nil || sweepErr != nil {
					t.Fatalf("settle %v, sweep %v", settleErr, sweepErr)
				}
				if !won && tc.elapsed == vendorTimeout {
					t.Fatal("sweeper expired an active vendor")
				}
				if err := store.ExpireAuthorized(ctx, sessionstore.DefaultMaxAttempts); err != nil {
					return err
				}
				if changed, err := store.Settle(ctx, a, c.Key, token, result); changed || won != (err == nil) {
					t.Fatalf("replay %t: %v", changed, err)
				}
				row, err := store.Lookup(ctx, a, c.Key)
				if err != nil || row.Paid != won || (won && (row.State != session.Complete || len(row.Result) == 0)) || (!won && (row.State != session.Pending || row.Route != session.Soniox)) {
					t.Fatalf("settled row %+v: %v", row, err)
				}
				var calls int
				var seconds float64
				err = pool.QueryRow(ctx, "SELECT COALESCE(sum(paid_calls),0),COALESCE(sum(speech_seconds),0) FROM owner_usage WHERE uid='owner'").Scan(&calls, &seconds)
				if err != nil || won != (calls == 1) || seconds != row.SpeechSeconds || won != (seconds == 1) {
					t.Fatalf("usage %d %v: %v", calls, seconds, err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestVendorReceiptSurvivesRelease(t *testing.T) {
	for _, recovery := range []string{"expiry", "replay"} {
		t.Run(recovery, func(t *testing.T) {
			ctx := t.Context()
			store, privacy, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q}
			vendor := &refusedVendor{}
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				c := admitPrivacyTestChunk(t, store, a, 100, session.Soniox)
				leases, claimErr := gpu.claimVendor(ctx, session.Soniox)
				if claimErr != nil || len(leases) != 1 {
					t.Fatalf("claim: %v %v", leases, claimErr)
				}
				if granted, err := store.Authorize(ctx, a, c.Key, leases[0].Reservation()); err != nil || !granted {
					t.Fatalf("authorize: %t %v", granted, err)
				}
				if recovery == "replay" {
					// Sequence increments survive rollback. Reject two writes before
					// allowing the receipt to commit in this disposable database.
					if _, err := pool.Exec(ctx, `CREATE SEQUENCE receipt_attempt;
						CREATE FUNCTION reject_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
						BEGIN
							IF nextval('receipt_attempt') <= 2 THEN RAISE EXCEPTION 'write interrupted'; END IF;
							RETURN NEW;
						END $$;
						CREATE TRIGGER reject_receipt BEFORE UPDATE OF result ON session_chunks
						FOR EACH ROW EXECUTE FUNCTION reject_receipt()`); err != nil {
						return err
					}
				}
				// Lose the worker immediately after it removes the vendor copy.
				pass, stop := context.WithTimeout(ctx, 15*time.Second)
				defer stop()
				transcript := speech.Transcript{
					Utterances: []speech.Utterance{{Text: "saved", Start: .1, End: .5}},
					Release: func() {
						row, err := store.Lookup(ctx, a, c.Key)
						if err != nil || row.State != session.Reserved || !row.Paid || !bytes.Contains(row.Result, []byte("saved")) {
							t.Fatalf("missing durable receipt at release: %+v %v", row, err)
						}
						stop()
					},
				}
				finishErr := gpu.finishVendor(pass, a, leases[0], transcript, .75, []session.SpeechSpan{{End: .75}})
				if !errors.Is(finishErr, context.Canceled) {
					t.Fatalf("interrupted settlement: %v", finishErr)
				}
				if recovery == "expiry" {
					if _, err := pool.Exec(ctx, "UPDATE session_chunks SET lease_until=statement_timestamp() WHERE chunk_key=$1", c.Key); err != nil {
						return err
					}
					if err := store.ExpireAuthorized(ctx, sessionstore.DefaultMaxAttempts); err != nil {
						return err
					}
				} else if err := gpu.vendorPass(ctx, session.Soniox, vendor); err != nil {
					return err
				}
				row, err := store.Lookup(ctx, a, c.Key)
				if err != nil || row.State != session.Complete || !row.Paid || row.SpeechSeconds != .75 || !bytes.Contains(row.Result, []byte("saved")) {
					t.Fatalf("recovered chunk: %+v %v", row, err)
				}
				if replayErr := gpu.vendorPass(ctx, session.Soniox, vendor); replayErr != nil || vendor.calls != 0 {
					t.Fatalf("replay sent %d vendor calls: %v", vendor.calls, replayErr)
				}
				var removed int
				worked, purgeErr := privacy.Purge(ctx, sessionprivacy.Eraser{Begin: noHold, Remove: func(_ context.Context, uid, key string) error {
					if uid != c.UID || key != string(c.Key) {
						t.Fatalf("wrong staging scope: %q %q", uid, key)
					}
					removed++
					return nil
				}})
				if purgeErr != nil || !worked || removed != 1 {
					t.Fatalf("staging purge: worked=%t removed=%d err=%v", worked, removed, purgeErr)
				}
				var calls, revision int
				var seconds float64
				err = pool.QueryRow(ctx, `SELECT paid_calls,speech_seconds,revision FROM owner_usage JOIN sessions USING(uid)
					WHERE uid='owner'`).Scan(&calls, &seconds, &revision)
				if err != nil || calls != 1 || seconds != .75 || revision != 1 {
					t.Fatalf("usage %d %v, revision %d: %v", calls, seconds, revision, err)
				}
				// Real settlement writes the first chunk before marking its session dirty.
				var beforeDirty bool
				err = pool.QueryRow(ctx, `SELECT c.settled_at < s.dirty_since FROM session_chunks c
					JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 AND c.chunk_key=$2`, c.UID, c.Key).Scan(&beforeDirty)
				if err != nil || !beforeDirty {
					t.Fatalf("first settlement before dirty marker = %t, err = %v", beforeDirty, err)
				}
				if err = privacy.Apply(ctx, sessionprivacy.Notice{UID: c.UID, Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true}); err != nil {
					return err
				}
				row, err = store.Lookup(ctx, a, c.Key)
				if err != nil || row.Result != nil {
					t.Fatalf("first settled chunk retains result = %t, err = %v", row.Result != nil, err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestVendorReceiptRefusalReleasesSoniox(t *testing.T) {
	ctx := t.Context()
	store, privacy, _, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q}
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := admitPrivacyTestChunk(t, store, a, 100, session.Soniox)
		leases, claimErr := gpu.claimVendor(ctx, session.Soniox)
		if claimErr != nil || len(leases) != 1 {
			t.Fatalf("claim: %v %v", leases, claimErr)
		}
		if granted, err := store.Authorize(ctx, a, c.Key, leases[0].Reservation()); err != nil || !granted {
			t.Fatalf("authorize: %t %v", granted, err)
		}
		if err := privacy.Apply(ctx, sessionprivacy.Notice{UID: c.UID, Revision: time.Unix(1234, 0), Refused: true}); err != nil {
			return err
		}
		var releases int
		transcript := speech.Transcript{
			Utterances: []speech.Utterance{{Text: "refused", Start: .1, End: .5}},
			Release:    func() { releases++ },
		}
		finishErr := gpu.finishVendor(ctx, a, leases[0], transcript, .75, []session.SpeechSpan{{End: .75}})
		if !errors.Is(finishErr, session.ErrLease) || releases != 1 {
			t.Fatalf("revoked receipt: released %d times, %v", releases, finishErr)
		}
		row, err := store.Lookup(ctx, a, c.Key)
		if err != nil || row.State != session.Failed || !row.Paid || row.Result != nil {
			t.Fatalf("refused chunk: %+v %v", row, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

// TestSonioxStagingOutlivesTheVendorPass keeps the sweep from deleting a copy
// a live pass may still release or read.
func TestSonioxStagingOutlivesTheVendorPass(t *testing.T) {
	if sessionstore.SonioxStagingGrace <= vendorLease {
		t.Fatalf("staging grace %v must exceed the vendor lease %v", sessionstore.SonioxStagingGrace, vendorLease)
	}
}

// Drive a single replay and claim cycle for the receipt and refusal checks.
func (s sessionGPU) vendorPass(ctx context.Context, route session.Route, vendor sessionVendor) error {
	var group sync.WaitGroup
	defer group.Wait()
	if err := s.replayVendor(ctx, route); err != nil {
		return err
	}
	claimed, err := s.startVendor(ctx, route, vendor, make(chan struct{}, 1), &group)
	if claimed {
		return errors.New("unexpected vendor claim")
	}
	return err
}

func TestVendorConcurrencyConfig(t *testing.T) {
	var cfg sessionConfig
	if err := cfg.read(envLookup(fixtureEnv())); err != nil || cfg.vendorConcurrency != 0 {
		t.Fatalf("disabled session: %d %v", cfg.vendorConcurrency, err)
	}
	env := preflightFullEnv()
	if err := cfg.read(envLookup(env)); err != nil || cfg.vendorConcurrency != 2 {
		t.Fatalf("default concurrency: %d %v", cfg.vendorConcurrency, err)
	}
	for _, raw := range []string{"0", "33", "bad", ""} {
		env["GO_BATCH_VENDOR_CONCURRENCY"] = raw
		if err := cfg.read(envLookup(env)); err == nil {
			t.Fatalf("accepted concurrency %q", raw)
		}
	}
	env["GO_BATCH_VENDOR_CONCURRENCY"] = "32"
	if err := cfg.read(envLookup(env)); err != nil || cfg.vendorConcurrency != 32 {
		t.Fatalf("upper bound: %d %v", cfg.vendorConcurrency, err)
	}
}

type blockingVendor struct {
	started chan struct{}
	release chan struct{}
}

func (v blockingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	v.started <- struct{}{}
	<-v.release
	return speech.Transcript{Utterances: []speech.Utterance{{Text: "word", Start: .1, End: .5}}}, nil
}

func seedVendorWork(t *testing.T, gpu *sessionGPU, routes []session.Route) {
	t.Helper()
	const owner = "owner"
	codec := crypt.New(strings.Repeat("a", 32))
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodDelete {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		parts := strings.Split(r.URL.Path, "/")
		key := parts[len(parts)-2]
		body, err := codec.Seal(owner, []byte("audio:"+key+":clip"))
		if err != nil {
			t.Error(err)
			return
		}
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	gpu.objects = batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "test", Codec: codec}
	err = gpu.queue.Tenant(t.Context(), owner, func(sc *queue.Scope) error {
		for i, route := range routes {
			start := float64(100 + i)
			key := session.Key(owner, start, sha256.Sum256([]byte("clip")))
			uri := fmt.Sprintf("gs://fixture/batch-pipeline/test/session-staging/owners/%x/%s/audio", sha256.Sum256([]byte(owner)), key)
			_, _, admitErr := gpu.store.Admit(t.Context(), sc.Admitting(), session.Chunk{
				UID: owner, Key: key, CaptureStart: start, CaptureEnd: start + 1,
				Route: route, State: session.Pending, Object: session.ObjectRef{URI: uri, Generation: 7},
				Metadata: json.RawMessage(`{"vendor_spans":[{"start":0,"end":1}]}`),
			})
			if admitErr != nil {
				return admitErr
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestVendorDispatchConcurrencyAndShutdown(t *testing.T) {
	for name, routes := range map[string][]session.Route{
		"parallel": {session.Soniox, session.Soniox, session.Soniox, session.Soniox},
		"single":   {session.Soniox, session.Soniox},
		"shared":   {session.Soniox, session.Modulate},
	} {
		t.Run(name, func(t *testing.T) {
			limit := len(routes) - 1
			env := preflightFullEnv()
			env["GO_BATCH_VENDOR_CONCURRENCY"] = strconv.Itoa(limit)
			var cfg sessionConfig
			if err := cfg.read(envLookup(env)); err != nil {
				t.Fatal(err)
			}
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, logger: slog.Default()}
			seedVendorWork(t, &gpu, routes)
			vendor := blockingVendor{make(chan struct{}, limit+1), make(chan struct{})}
			vendors := make(map[session.Route]sessionVendor)
			vendors[session.Soniox], vendors[session.Modulate] = vendor, vendor
			runtime := sessionRuntime{gpu: gpu, vendorConcurrency: cfg.vendorConcurrency, vendors: vendors}
			ctx, cancel := context.WithCancel(t.Context())
			var group sync.WaitGroup
			runtime.startVendors(ctx, &group)
			done := make(chan struct{})
			go func() {
				group.Wait()
				close(done)
			}()
			finish := sync.OnceFunc(func() {
				cancel()
				close(vendor.release)
				<-done
			})
			defer finish()
			deadline := time.After(950 * time.Millisecond)
			for range limit {
				select {
				case <-vendor.started:
				case <-deadline:
					t.Fatal("dispatch waited a tick between claims")
				}
			}
			select {
			case <-vendor.started:
				t.Fatal("exceeded the configured limit")
			case <-time.After(50 * time.Millisecond):
			}
			var pending int
			if err := pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE state='pending'").Scan(&pending); err != nil || pending != 1 {
				t.Fatalf("claimed beyond capacity: pending=%d err=%v", pending, err)
			}
			vendor.release <- struct{}{}
			select {
			case <-vendor.started:
			case <-time.After(950 * time.Millisecond):
				t.Fatal("a freed slot did not refill immediately")
			}
			cancel()
			select {
			case <-done:
				t.Fatal("shutdown returned before vendor calls finished")
			case <-time.After(50 * time.Millisecond):
			}
			finish()
		})
	}
}

func TestVendorDispatchIdle(t *testing.T) {
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, logger: slog.Default()}
	before := pool.Stat().AcquireCount()
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan struct{})
	go func() {
		defer close(done)
		gpu.runVendor(ctx, session.Soniox, &refusedVendor{}, make(chan struct{}, 8))
	}()
	defer func() { cancel(); <-done }()
	// Each idle cycle uses one receipt transaction and one claim.
	time.Sleep(500 * time.Millisecond)
	if got := pool.Stat().AcquireCount() - before; got != 2 {
		t.Fatalf("idle first half-second: %d pool acquisitions, want 2", got)
	}
	time.Sleep(time.Second)
	if got := pool.Stat().AcquireCount() - before; got != 4 {
		t.Fatalf("idle after one tick: %d pool acquisitions, want 4", got)
	}
}
