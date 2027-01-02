package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type pendingFixture struct {
	t       *testing.T
	pool    *pgxpool.Pool
	queue   *queue.Store
	store   *sessionstore.Store
	privacy sessionprivacy.Store
	docs    docstoretest.Bench
	edge    sessionHTTP
}

func openPendingFixture(t *testing.T) pendingFixture {
	t.Helper()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	docs := docstoretest.Open(t)
	return pendingFixture{t: t, pool: pool, queue: q, store: store, privacy: privacy, docs: docs, edge: sessionHTTP{
		queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared,
		ownerPending: func(ctx context.Context, uid string) (bool, error) {
			return sessionprivacy.OwnerPending(ctx, docs.Store, uid)
		},
	}}
}

func (f pendingFixture) exec(sql string) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), sql); err != nil {
		f.t.Fatal(err)
	}
}

// upload posts one silent clip, optionally for a named conversation.
func (f pendingFixture) upload(capture float64, conversation string) (int, string) {
	f.t.Helper()
	audio := silentSessionWAV()
	content := fmt.Sprintf("%x", sha256.Sum256(fmt.Appendf(nil, "%v/%s", capture, conversation)))
	body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", ContentID: content,
		Keys: []session.IdempotencyKey{session.Key("owner", capture, sha256.Sum256(audio))},
		Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU,
			Meta: session.Metadata{EngineEpoch: 1, ConversationID: conversation}}}})
	if err != nil {
		f.t.Fatal(err)
	}
	w := httptest.NewRecorder()
	f.edge.admit(w, httptest.NewRequestWithContext(f.t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
		sessionOwnerProof{uid: "owner"})
	return w.Code, w.Header().Get("X-Omi-Session-Rejection")
}

// admitted counts everything an accepted or staged upload leaves behind.
func (f pendingFixture) admitted() (n int) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), `SELECT (SELECT count(*) FROM session_chunks)
		+(SELECT count(*) FROM session_external_parts)+(SELECT count(*) FROM session_external_receipts)`).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

// manifest runs the store's own fence, which repeats the check at commit.
func (f pendingFixture) manifest(capture float64, conversation string) error {
	meta, err := json.Marshal(session.Metadata{EngineEpoch: 1, ConversationID: conversation})
	if err != nil {
		f.t.Fatal(err)
	}
	key := session.Key("owner", capture, sha256.Sum256([]byte("manifest")))
	return f.queue.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error {
		_, _, err := f.store.AdmitUpload(f.t.Context(), sc.Admitting(), key.UploadID(), []session.Chunk{{UID: "owner", Key: key,
			CaptureStart: capture, CaptureEnd: capture + 1, State: session.Silent, Metadata: meta}},
			session.UploadDetails{EngineEpoch: 1, ContentID: string(key), Keys: []session.IdempotencyKey{key}, Files: 1, Lane: "fresh"})
		return err
	})
}

const addPurge = `INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,capture_start_s,capture_end_s) VALUES `

// A refusal that can still lift is answered 503, and one that cannot stays 410. Neither admits the audio.
func TestUploadRefusalSaysWhetherItCanLift(t *testing.T) {
	t.Parallel()
	const at = 1000.0
	for name, tc := range map[string]struct {
		purges, conversation, tag string
	}{
		"purge not fenced yet":                  {"('owner','gone',NULL,NULL,NULL)", "", "privacy_pending"},
		"undecided purge over this time":        {"('owner','gone',NULL,900,1100)", "", "privacy_pending"},
		"fenced deletion over this time":        {"('owner','gone',now(),900,1100)", "", "privacy"},
		"fenced deletion within the gap":        {"('owner','gone',now(),800,900)", "", "privacy"},
		"fenced deletion wins over an open one": {"('owner','gone',now(),900,1100),('owner','next',NULL,NULL,NULL)", "", "privacy"},
		"purge names this conversation":         {"('owner','gone',NULL,NULL,NULL)", "gone", "privacy"},
		"fenced deletion elsewhere":             {"('owner','gone',now(),100,200)", "", ""},
		"purge of another conversation":         {"('owner','gone',NULL,NULL,NULL)", "keep", ""},
		"another owner's purge":                 {"('other','gone',NULL,NULL,NULL)", "", ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := openPendingFixture(t)
			f.exec(addPurge + tc.purges)
			status := map[string]int{"": 200, "privacy": 410, "privacy_pending": 503}[tc.tag]
			if got, tag := f.upload(at, tc.conversation); got != status || tag != tc.tag {
				t.Fatalf("upload = %d %q, want %d %q", got, tag, status, tc.tag)
			}
			if n := f.admitted(); (n == 0) != (tc.tag != "") {
				t.Fatalf("answer %q left %d rows", tc.tag, n)
			}
			err := f.manifest(at, tc.conversation)
			if errors.Is(err, queue.ErrErased) != (tc.tag != "") || errors.Is(err, session.ErrPrivacyPending) != (tc.tag == "privacy_pending") {
				t.Fatalf("commit fence = %v", err)
			}
		})
	}
}

// The authority decides whether an owner's refusal can lift. The upload is refused in every case.
func TestOwnerRefusalLiftsOnlyWithoutALastingReason(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		authority map[string]any
		purges    string
		tag       string
	}{
		"protection cleanup":             {map[string]any{"purging": true}, "", "privacy_pending"},
		"cleanup finished, copy behind":  {map[string]any{"purging": false}, "", "privacy_pending"},
		"cleanup and the user's refusal": {map[string]any{"purging": true, "go_user_refused": true}, "", "privacy"},
		"user's refusal":                 {map[string]any{"go_user_refused": true}, "", "privacy"},
		"cancellable account deletion":   {map[string]any{"purging": true, "go_deletion_refused": true}, "", "privacy"},
		"account deletion":               {map[string]any{"purging": true, "go_deleting": true}, "", "privacy"},
		"erased account":                 {map[string]any{"purging": true, "blocked": true}, "", "privacy"},
		"malformed authority":            {map[string]any{"purging": true, "blocked": "true"}, "", "privacy"},
		"no authority":                   {nil, "", "privacy"},
		"cleanup over a fenced deletion": {map[string]any{"purging": true}, "('owner','gone',now(),900,1100)", "privacy"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := openPendingFixture(t)
			if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true}); err != nil {
				t.Fatal(err)
			}
			if tc.purges != "" {
				f.exec(addPurge + tc.purges)
			}
			if tc.authority != nil {
				key := fmt.Sprintf("%x", sha256.Sum256([]byte("owner")))
				tc.authority["go_owner_key"], tc.authority["go_revision"] = key, time.Unix(1235, 0)
				if _, err := f.docs.Raw.Collection("batch_pipeline_privacy").Doc(key).Set(t.Context(), tc.authority); err != nil {
					t.Fatal(err)
				}
			}
			status := map[string]int{"privacy": 410, "privacy_pending": 503}[tc.tag]
			// The answer must not move this store's copy, so a second try is refused too.
			for range 2 {
				if got, tag := f.upload(1000, ""); got != status || tag != tc.tag {
					t.Fatalf("upload = %d %q, want %d %q", got, tag, status, tc.tag)
				}
			}
			if n := f.admitted(); n != 0 {
				t.Fatalf("refused owner's upload left %d rows", n)
			}
		})
	}
}

// The same upload, retried after the purge is fenced, gets its real answer.
func TestPendingUploadGetsItsAnswerOnceThePurgeIsFenced(t *testing.T) {
	t.Parallel()
	f := openPendingFixture(t)
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','gone',100,200)`)
	if err := f.privacy.EnqueueConversation(t.Context(), "owner", "gone"); err != nil {
		t.Fatal(err)
	}
	expect := func(capture float64, want int) {
		t.Helper()
		if got, tag := f.upload(capture, ""); got != want {
			t.Fatalf("capture at %v = %d %q, want %d", capture, got, tag, want)
		}
	}
	expect(1000, http.StatusServiceUnavailable)
	expect(150, http.StatusServiceUnavailable)
	if worked, err := f.privacy.Purge(t.Context(), sessionprivacy.Eraser{}); !worked || err != nil {
		t.Fatalf("fence = %t, %v", worked, err)
	}
	expect(1000, http.StatusOK)
	expect(150, http.StatusGone)
}
