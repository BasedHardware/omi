package main

import (
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRecordBucketsHaveNoDefault(t *testing.T) {
	for _, c := range []struct {
		batch, private, want string
		fails                bool
	}{
		{"", "", "", false},
		{"batch", "", "", true},
		{"batch", " ", "", true},
		{"batch", "configured", "configured", false},
	} {
		t.Setenv("BUCKET_BATCH_PIPELINE", c.batch)
		t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", c.private)
		_, private, err := recordBuckets()
		if private != c.want || (err != nil) != c.fails {
			t.Fatalf("batch=%q private=%q: got %q, %v", c.batch, c.private, private, err)
		}
	}
}

func TestUploadRefusesToStartWithoutThePrivateBucket(t *testing.T) {
	pool, err := pgxpool.New(t.Context(), "postgres://unused@127.0.0.1:1/unused") // connects only on first use
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("GO_BATCH_SESSION_UID_ALLOWLIST", "protected-owner")
	t.Setenv("BUCKET_BATCH_PIPELINE", "batch")
	b := &batch{jobs: &queue.Store{}, audioPool: pool, uploadPool: pool, uploadObjects: batchobjects.SessionObjects{},
		secret: "fixture", redis: &redisx.Client{}}
	for private, fails := range map[string]bool{"": true, "configured": false} {
		t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", private)
		if _, _, err = b.uploadParts(clock.Fixed{T: time.Unix(1800000100, 0)}); (err != nil) != fails {
			t.Fatalf("private=%q: %v", private, err)
		}
	}
}
