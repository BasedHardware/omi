package main

import (
	"context"
	"crypto/sha256"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSettleWakesOnlyCommittedTerminalUploads(t *testing.T) {
	ctx := t.Context()
	store, _, _, q := openSessionHTTPTestStores(t)
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "receipt")
	channel := "dev:sync_receipt_ready:" + uid
	sub, subErr := redis.Subscribe(ctx, channel)
	if subErr != nil {
		t.Fatal(subErr)
	}
	defer sub.Close()
	calls := 0
	store.ReceiptCandidates = func(ctx context.Context, owner string, ids []string) {
		calls++
		if owner != uid {
			t.Fatal("wrong receipt owner")
		}
		if err := wakeFinished(ctx, store, redis, "dev", owner, ids); err != nil {
			t.Fatal(err)
		}
	}
	handle := "bp_go_" + strings.Repeat("a", 64)
	note := "dev:sync_receipt_done:" + uid + ":" + handle
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		var chunks []session.Chunk
		for _, start := range []float64{100, 102} {
			key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
			chunks = append(chunks, session.Chunk{UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + 1,
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
		}
		if _, _, err := store.AdmitUpload(ctx, a, handle, chunks, session.UploadDetails{Files: 1, Lane: "fresh"}); err != nil {
			return err
		}
		leases, err := store.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(leases) != 2 {
			t.Fatalf("claim: %d, %v", len(leases), err)
		}
		for i, lease := range leases {
			key, token := lease.Chunk.Key, lease.Reservation()
			if ok, err := store.Authorize(ctx, a, key, token); err != nil || !ok {
				t.Fatalf("authorize: %v, %v", ok, err)
			}
			result := session.Result{Paid: true, Failed: i == 1}
			for attempt := range 2 {
				if changed, err := store.Settle(ctx, a, key, token, result); err != nil || changed != (attempt == 0) {
					t.Fatalf("settle: %v, %v", changed, err)
				}
			}
			if i == 0 {
				if _, found, err := redis.Get(ctx, note); err != nil || found {
					t.Fatalf("partial upload woke: %v, %v", found, err)
				}
			}
		}
		return nil
	})
	if err != nil || calls != 2 {
		t.Fatalf("post-commit calls: %d, %v", calls, err)
	}
	select {
	case msg := <-sub.Messages():
		if msg.Channel != channel || msg.Payload != handle {
			t.Fatalf("unexpected wake: %+v", msg)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("no receipt wake")
	}
	if value, found, err := redis.Get(ctx, note); err != nil || !found || value != "1" {
		t.Fatalf("note: %q, %v, %v", value, found, err)
	}
	if ttl, err := redis.Do(ctx, "TTL", note); err != nil || ttl.Int < 3590 || ttl.Int > 3600 {
		t.Fatalf("note expiry: %v, %v", ttl, err)
	}
}

func TestReceiptRedisTLSFollowsPythonEnv(t *testing.T) {
	t.Parallel()
	env := map[string]string{"REDIS_DB_HOST": "10.0.0.1", "REDIS_DB_PORT": "6379", "OMI_FLAGS_FIRESTORE_PROJECT": "demo"}
	var off receiptConfig
	if err := off.read(envLookup(env)); err != nil || off.tls || off.tlsCA != "" {
		t.Fatalf("default receipts = %+v, %v", off, err)
	}
	env["REDIS_DB_TLS"], env["REDIS_DB_TLS_CA_CERT"] = "1", "/etc/redis/ca.pem"
	var on receiptConfig
	if err := on.read(envLookup(env)); err != nil || !on.tls || on.tlsCA != "/etc/redis/ca.pem" {
		t.Fatalf("TLS receipts = %+v, %v", on, err)
	}
	env["REDIS_DB_TLS"] = "tls"
	var bad receiptConfig
	if err := bad.read(envLookup(env)); err == nil || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
		t.Fatalf("unknown REDIS_DB_TLS: %v", err)
	}
}
