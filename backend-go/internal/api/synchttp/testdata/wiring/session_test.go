package wiring

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The decoder boundary supplies one known silent chunk. The HTTP shell,
// content lease, session admission, status reads and Redis are real.
func TestGoUploadKeepsTheCommittedSessionHandle(t *testing.T) {
	f := open(t)
	h := queuetest.Open(t, queuetest.Policy())
	pool, poolErr := pgxpool.New(t.Context(), h.URL)
	if poolErr != nil {
		t.Fatal(poolErr)
	}
	t.Cleanup(pool.Close)
	store := sessionstore.New(pool, h.Store)
	if err := store.Migrate(t.Context(), sessionstore.HiddenSpeechFile); err != nil {
		t.Fatal(err)
	}
	privacy := sessionprivacy.New(pool)
	if err := privacy.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	intake := session.Intake{Queue: h.Store, Store: store}
	audio := session.Audio{Bytes: make([]byte, 32000), Duration: 1, Silent: true, CaptureStart: 1800000000}
	key := session.Key(f.owner, audio.CaptureStart, sha256.Sum256(audio.Bytes))
	f.worker.admitSession = func(ctx context.Context, c apix.Call, b api.Batch) (api.AdmissionReceipt, error) {
		details := session.UploadDetails{ContentID: b.ContentID, EngineEpoch: 1, Keys: []session.IdempotencyKey{key}, Files: len(b.Files), Lane: b.Lane}
		r, err := intake.AdmitUpload(ctx, c.Tenant(), []session.Audio{audio}, details)
		if err != nil {
			return api.AdmissionReceipt{}, err
		}
		return syncreceipts.Admission(c, details, r)
	}
	f.worker.lookupSession = func(ctx context.Context, c apix.Call, id string) (api.Status, bool, error) {
		var u sessionstore.UploadStatus
		err := h.Store.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
			var readErr error
			u, readErr = store.Status(ctx, sc.Admitting(), id)
			return readErr
		})
		if errors.Is(err, session.ErrAbsent) {
			return api.Status{}, false, nil
		}
		return api.Status{JobID: u.JobID, State: u.Status, Files: u.Files, Segments: u.Total, Lane: u.Lane, Poll: &u.PollAfter}, err == nil, err
	}
	const wal = "\x01\x00\x00\x00a"
	body, headers := upload(t, wal)
	first := f.request(t, f.owner, "POST", path, body, headers)
	check(t, first, 202, key.UploadID())
	check(t, first, 202, `"status":"queued"`)
	check(t, first, 202, `"poll_after_ms":3000`)
	check(t, f.request(t, f.owner, "GET", path+"/"+key.UploadID(), "", nil), 200, `"status":"completed"`)
	check(t, f.request(t, "other", "GET", path+"/"+key.UploadID(), "", nil), 404, "not found")
	check(t, f.request(t, f.owner, "POST", path, body, headers), 202, `"status":"completed"`)
	meta := fmt.Sprintf(`{"conversation_id":"conv","files":[{"name":"%s","sha256":"%x"}]}`, name, sha256.Sum256([]byte(wal)))
	headers["X-Omi-Wal-Receipt"] = "lookup"
	check(t, f.request(t, f.owner, "PUT", path, meta, headers), 202, key.UploadID())
	check(t, f.request(t, "other", "PUT", path, meta, headers), 204, "")
	f.worker.lookupSession = nil
	check(t, f.request(t, f.owner, "POST", path, body, headers), 503, "sync_batch_unavailable")
	check(t, f.request(t, f.owner, "PUT", path, meta, headers), 204, "")
	if f.worker.stages.Load() != 1 || f.worker.admissions.Load() != 1 {
		t.Fatal("retry repeated admission")
	}
}

func TestWrongContentCannotAcknowledgeUpload(t *testing.T) {
	f := open(t)
	f.worker.admitSession = func(_ context.Context, _ apix.Call, b api.Batch) (api.AdmissionReceipt, error) {
		return api.AdmissionReceipt{ContentID: "different", Status: api.Status{
			JobID: "bp_go_" + b.ContentID, State: "queued", Segments: 1, Poll: new(3000),
		}}, nil
	}
	body, headers := upload(t, "first")
	check(t, f.request(t, f.owner, "POST", path, body, headers), 503, "sync_batch_unavailable")
	check(t, f.request(t, f.owner, "POST", path, body, headers), 409, "sync_content_in_progress")
}
