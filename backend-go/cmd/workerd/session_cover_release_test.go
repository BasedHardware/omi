package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// everyCopy is a bucket that still has every staged copy.
type everyCopy struct{}

func (everyCopy) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]session.StoredCopy, error) {
	return slices.Repeat([]session.StoredCopy{{Found: true}}, len(chunks)), nil
}

// A device upload is held for days without cover, then released by a paid save.
// Its words must reach a published conversation from every state a hold leaves.
func TestReleasedDeviceUploadReachesAConversation(t *testing.T) {
	for name, tc := range map[string]struct{ matches, saved, expired bool }{
		"never saved":                           {matches: true},
		"already joined its recording":          {matches: true, saved: true},
		"closed as empty, own conversation":     {saved: true, expired: true},
		"closed as empty, joined a recording":   {matches: true, saved: true, expired: true},
		"expired before it was saved or closed": {matches: true, expired: true},
	} {
		t.Run(name, func(t *testing.T) {
			ctx := t.Context()
			f, wire := closedUpload(t, false)
			now := time.Now()
			f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.Fixed{T: now}}
			f.store.Copies = everyCopy{}
			recording := f.recording()
			recording["record_audio_closed"] = !tc.matches
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(ctx, recording); err != nil {
				t.Fatal(err)
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit = %d", code)
			}
			if err := f.pool.QueryRow(ctx, `SELECT session_id FROM session_chunks WHERE state='pending' AND allowance_deadline IS NOT NULL`).Scan(&f.sid); err != nil {
				t.Fatalf("the upload was not held: %v", err)
			}
			publish := func() {
				t.Helper()
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			if tc.saved {
				publish()
				if live := f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL AND live") == 1; live != tc.matches {
					t.Fatalf("joined the recording = %v", live)
				}
			}
			for _, query := range []string{
				`UPDATE session_chunks SET received_at=received_at-interval '5 days',allowance_deadline=allowance_deadline-interval '5 days'`,
				`UPDATE sessions SET last_chunk_at=last_chunk_at-interval '5 days',initialize_started_at=initialize_started_at-interval '5 days'`,
			} {
				if _, err := f.pool.Exec(ctx, query); err != nil {
					t.Fatal(err)
				}
			}
			want := sessionstore.PaidRelease{State: "processing", Chunks: 1, Seconds: 6}
			if tc.expired {
				want.Reopened = 1
				if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 hour'`); err != nil {
					t.Fatal(err)
				}
				if leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute); err != nil || len(leases) != 0 {
					t.Fatalf("expired hold was claimed: %+v %v", leases, err)
				}
			}
			if tc.saved && tc.expired {
				publish()
				if f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND conversation_id IS NULL") != 1 {
					t.Fatal("the expired session was not closed as empty")
				}
			}
			claim := session.AllowanceClaim{Funded: true, Period: now.UTC().Format("2006-01")}
			if got, err := f.store.ReleasePaid(ctx, f.uid, "cover-release:test", &claim, false); err != nil || got != want {
				t.Fatalf("release = %+v %v", got, err)
			}
			f.settle()
			publish()
			publish()
			var id string
			if err := f.pool.QueryRow(ctx, `SELECT COALESCE(conversation_id,'') FROM sessions`).Scan(&id); err != nil || id == "" || f.state().flushed != 1 {
				t.Fatalf("released words have no conversation: id=%q flushed=%d %v", id, f.state().flushed, err)
			}
			doc, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Get(ctx)
			if err != nil || doc.Data()["has_content"] != true {
				t.Fatalf("conversation is not published: %v", err)
			}
			// Released words owe their playable audio like any other publication.
			if f.count(`SELECT count(*) FROM sessions s WHERE s.audio_retry_at IS NOT NULL AND EXISTS (
				SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.audio_state IS NULL)`) != 1 {
				t.Fatal("the released publication owes no audio save")
			}
		})
	}
}

// The owner switched cloud sync off while the upload waited for minutes, and then paid. Its words are
// published and its audio goes, as for any upload accepted before the switch.
func TestAPaymentAfterCloudSyncOffPublishesHeldAudioThenErasesIt(t *testing.T) {
	f, wire := closedUpload(t, false)
	now := time.Now()
	f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.Fixed{T: now}}
	f.store.Copies = everyCopy{}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit = %d", code)
	}
	if err := f.pool.QueryRow(t.Context(), `SELECT session_id FROM session_chunks WHERE state='pending' AND allowance_deadline IS NOT NULL`).Scan(&f.sid); err != nil {
		t.Fatalf("the upload was not held: %v", err)
	}
	f.cloudSync(false, "1")
	claim := session.AllowanceClaim{Funded: true, Period: now.UTC().Format("2006-01")}
	if got, err := f.store.ReleaseOlder(t.Context(), f.uid, "older", &claim, false); err != nil || got != (sessionstore.PaidRelease{State: "none", StorageOff: true}) {
		t.Fatalf("older = %+v %v", got, err)
	}
	if got, err := f.store.ReleasePaid(t.Context(), f.uid, "payment", &claim, false); err != nil || got != (sessionstore.PaidRelease{State: "processing", Chunks: 1, Seconds: 6}) {
		t.Fatalf("payment = %+v %v", got, err)
	}
	f.settle()
	f.publishTwice()
	for range 2 {
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if words, audio := f.words(f.sid), f.audioLeft(); words != 1 || audio != 0 {
		t.Fatalf("published %d chunks, kept the audio of %d", words, audio)
	}
}

// The route asks the bucket itself. An outage is a 503 that the caller retries, and a missing copy is not.
// A sealed epoch stays closed even when Go continued it.
func TestPaidReleaseReopensOnlyAudioTheBucketStillHas(t *testing.T) {
	for name, deleted := range map[string]bool{"stored": false, "deleted": true, "older": false, "barred": false} {
		k := newKeptAudio(t, true)
		now := time.Now()
		db := docstoretest.Open(t)
		if _, err := db.Raw.Collection("users").Doc("owner").Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
		k.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
		k.gpu.store.Copies = k.gpu.objects
		if _, err := k.pool.Exec(t.Context(), "UPDATE session_chunks SET allowance_deadline=now()-interval '1 hour'"); err != nil {
			t.Fatal(err)
		}
		if leases, err := k.gpu.store.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); err != nil || len(leases) != 0 {
			t.Fatalf("expired hold was claimed: %+v %v", leases, err)
		}
		body := `{"key":"cover-release:a"}`
		release := func() (int, string) {
			w := httptest.NewRecorder()
			r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPaidRelease, strings.NewReader(body))
			sessionHTTP{queue: k.gpu.queue, store: k.gpu.store}.paidRelease(w, r,
				sessionOwnerProof{uid: "owner", allowance: &session.AllowanceClaim{Funded: true, Period: now.UTC().Format("2006-01")}})
			return w.Code, w.Body.String()
		}
		if name == "older" {
			if _, err := k.pool.Exec(t.Context(), `INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1);
				INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys) VALUES ('owner',repeat('a',64),2,'handle',true,ARRAY['key'])`); err != nil {
				t.Fatal(err)
			}
			if code, got := release(); code != http.StatusOK || !strings.Contains(got, `"state":"none"`) {
				t.Fatalf("not asked for = %d %s", code, got)
			}
			k.want(session.Failed, session.GPU)
			continue
		}
		k.bucket.down = true
		if code, reply := release(); code != http.StatusServiceUnavailable {
			t.Fatalf("storage outage = %d %s", code, reply)
		}
		k.want(session.Failed, session.GPU)
		k.bucket.down = false
		if name == "barred" {
			k.bucket.barred = true
			for _, key := range []string{"payment", "again"} {
				body = `{"key":"` + key + `"}`
				code, got := release()
				var receipt map[string]any
				if code != http.StatusOK || json.Unmarshal([]byte(got), &receipt) != nil ||
					receipt["state"] != "capped" || receipt["still_held"] != 1.0 || receipt["barred"] != 1.0 ||
					receipt["closed"] != 0.0 || receipt["unsealed"] != 0.0 || receipt["retry_comparison"] != false {
					t.Fatalf("barred = %d %s", code, got)
				}
				k.want(session.Failed, session.GPU)
			}
			k.bucket.barred = false
			body = `{"key":"clear"}`
		}
		state, answer := session.Pending, `"reopened":1`
		if deleted {
			delete(k.bucket.objects, k.prefix+"audio")
			state, answer = session.Failed, `"closed":1`
		}
		if code, reply := release(); code != http.StatusOK || !strings.Contains(reply, answer) || !strings.Contains(reply, `"not_considered":0`) || strings.Contains(reply, "unproven") {
			t.Fatalf("%s: %d %s", name, code, reply)
		}
		k.want(state, session.GPU)
	}
}

// The signed decision reaches a release only under its own proof and route, and
// the owner list only opens to the backend's identity.
func TestCoverDueOutlivesTheComputeRouteLimit(t *testing.T) {
	var left time.Duration
	auth := batchComputeEndpoint{caller: func(context.Context, string) int { return http.StatusOK }}
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionCoverDuePath, http.NoBody)
	r.Header.Set("Authorization", "Bearer backend")
	auth.authenticateWithin(coverDueTimeout, func(_ http.ResponseWriter, r *http.Request) {
		deadline, _ := r.Context().Deadline()
		left = time.Until(deadline)
	})(httptest.NewRecorder(), r)
	if left <= batchComputeTimeout {
		t.Fatalf("left = %s", left)
	}
}

func TestCoverRoutesTakeTheSignedDecisionAndTheBackendIdentity(t *testing.T) {
	ctx := t.Context()
	store, _, pool, q := openSessionHTTPTestStores(t)
	now := time.Now()
	db := docstoretest.Open(t)
	if _, err := db.Raw.Collection("users").Doc("promo").Set(ctx, map[string]any{}); err != nil {
		t.Fatal(err)
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	if err := q.Tenant(ctx, "promo", func(sc *queue.Scope) error {
		_, _, err := store.Admit(ctx, sc.Admitting(), session.Chunk{UID: "promo", Key: session.Key("promo", 100, [32]byte{1}),
			State: session.Pending, Route: session.Soniox, CaptureStart: 100, CaptureEnd: 108,
			Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}})
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE session_chunks SET allowance_deadline=now()+interval '1 hour'"); err != nil {
		t.Fatal(err)
	}
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	mux := http.NewServeMux()
	sessionHTTP{queue: q, store: store, secret: secret, clock: clock.Fixed{T: now}}.mount(mux)
	registerSessionCoverDue(mux, batchComputeEndpoint{caller: func(_ context.Context, token string) int {
		if token != "backend" {
			return http.StatusForbidden
		}
		return http.StatusOK
	}}, store)
	send := func(path, body string, headers map[string]string) (int, map[string]any) {
		t.Helper()
		r := httptest.NewRequestWithContext(ctx, http.MethodPost, path, strings.NewReader(body))
		for name, value := range headers {
			r.Header.Set(name, value)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		var reply map[string]any
		if w.Code == http.StatusOK || w.Code == http.StatusUnprocessableEntity {
			if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil {
				t.Fatal(err)
			}
		}
		return w.Code, reply
	}
	const list = `{"version":1,"limit":10}`
	for token, want := range map[string]int{"backend": http.StatusOK, "someone": http.StatusForbidden} {
		code, reply := send(sessionCoverDuePath, list, map[string]string{"Authorization": "Bearer " + token})
		if code != want {
			t.Fatalf("list as %s = %d %v", token, code, reply)
		}
		if want != http.StatusOK {
			continue
		}
		owners, ok := reply["owners"].([]any)
		if !ok || len(owners) != 1 || reply["next"] != "" {
			t.Fatalf("list = %v", reply)
		}
		if due, ok := owners[0].(map[string]any); !ok || due["uid"] != "promo" {
			t.Fatalf("owner = %v", owners[0])
		}
	}
	if code, _ := send(sessionCoverDuePath, `{"version":1,"limit":0}`, map[string]string{"Authorization": "Bearer backend"}); code != http.StatusBadRequest {
		t.Fatalf("empty page = %d", code)
	}
	sign := func(message string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(message))
		return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	owner := base64.RawURLEncoding.EncodeToString([]byte("promo")) + ":" + strconv.FormatInt(now.Unix()+30, 10)
	claim := "funded:" + now.UTC().Format("2006-01")
	release := func(route, body string) (int, map[string]any) {
		t.Helper()
		return send(sessionPaidRelease, body, map[string]string{
			"X-Omi-Session-Owner":  owner + "." + sign("POST\n"+sessionPaidRelease+"\n"+owner),
			sessionAllowanceHeader: claim + "." + sign("allowance\nPOST\n"+route+"\n"+owner+"\n"+claim),
		})
	}
	const ordinary = `{"key":"cover-release:a"}`
	// Workerd's own plan read knows no promotion. Only the edge's decision for this route covers the owner.
	if code, got := release(sessionAdmissionPath, ordinary); code != http.StatusOK || got["state"] != "unpaid" {
		t.Fatalf("a decision signed for another route = %d %v", code, got)
	}
	for _, body := range []string{`{"key":"cover-release:a","older":true,"dry_run":true}`, `{"key":"cover-release:a","older":true}`} {
		code, got := release(sessionPaidRelease, body)
		if code != http.StatusUnprocessableEntity || got["version"] != float64(batchComputeVersion) || got["error"] != "older audio releases are disabled" {
			t.Fatalf("older release = %d %v", code, got)
		}
	}
	for _, body := range []string{
		`{"key":"cover-release:a","older":null}`,
		`{"key":"cover-release:a","OLDer":null}`,
		`{"key":"cover-release:a","older":false}`,
		`{"key":"cover-release:a","older":"true"}`,
		`{"key":"cover-release:a","older":true,"Older":false}`,
		`{"key":"cover-release:a","OLDER":false,"older":false}`,
		`{"key":"cover-release:a","older":true,"older":null}`,
	} {
		if code, _ := release(sessionPaidRelease, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("invalid older field = %d", code)
		}
	}
	// An ordinary payment still releases the chunk. No rejection consumed its key.
	code, got := release(sessionPaidRelease, ordinary)
	if code != http.StatusOK || got["state"] != "processing" || got["chunks"] != 1.0 || got["seconds"] != 8.0 || got["reopened"] != 0.0 {
		t.Fatalf("ordinary payment = %d %v", code, got)
	}
}

// Go joined one file to a live recording, so the deletion of that recording has a time, but only that
// file's. Another file of the recording, an hour later and without its name, stays closed too.
func TestOlderAudioOfADeletedRecordingThatGoJoinedStaysClosed(t *testing.T) {
	k := newKeptAudio(t, true)
	db := docstoretest.Open(t)
	if _, err := db.Raw.Collection("users").Doc("owner").Set(t.Context(), map[string]any{}); err != nil {
		t.Fatal(err)
	}
	k.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.System{}}
	k.gpu.store.Copies = k.gpu.objects
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := k.pool.Exec(t.Context(), sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 hour'")
	if leases, err := k.gpu.store.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); err != nil || len(leases) != 0 {
		t.Fatalf("expired hold was claimed: %+v %v", leases, err)
	}
	start := float64(handoverKeyStart) - 3600
	k.tenant(func(a queue.Admitting) error {
		_, _, err := k.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: session.Key("owner", start, sha256.Sum256([]byte("gap"))),
			CaptureStart: start, CaptureEnd: start + 40, State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: "gs://fixture/gap", Generation: 1}, Metadata: json.RawMessage(`{"engine_epoch":1,"conversation_id":"live"}`)})
		return err
	})
	exec(`UPDATE session_chunks SET state='complete',settled_at=now(),allowance_deadline=NULL WHERE capture_start_s=$1`, start)
	exec(`UPDATE sessions SET conversation_id='live',flushed=1,revision=1,dirty_since=NULL WHERE target_conversation_id='live'`)
	exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)`)
	exec(`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys) VALUES ('owner',repeat('a',64),2,'handle',true,ARRAY['key'])`)
	older := func(key string, dryRun bool) sessionstore.PaidRelease {
		t.Helper()
		got, err := k.gpu.store.ReleaseOlder(t.Context(), "owner", key, &session.AllowanceClaim{Funded: true}, dryRun)
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	if got := older("before", true); got.Reopened != 1 {
		t.Fatalf("before the deletion = %+v", got)
	}
	if err := k.privacy.EnqueueConversation(t.Context(), "owner", "live"); err != nil {
		t.Fatal(err)
	}
	k.purge()
	var partial bool
	if err := k.pool.QueryRow(t.Context(), `SELECT capture_start_s=$1 AND capture_end_s=$1+40 AND finished_at IS NOT NULL
		FROM session_privacy_purges WHERE uid='owner' AND conversation_id='live'`, start).Scan(&partial); err != nil || !partial {
		t.Fatalf("the deletion does not have the joined file's time: %v", err)
	}
	if got := older("dry", true); got.Chunks != 0 || got.AfterDeletion != 1 {
		t.Fatalf("dry run = %+v", got)
	}
	if got := older("one", false); got != (sessionstore.PaidRelease{State: "none"}) {
		t.Fatalf("release = %+v", got)
	}
	k.want(session.Failed, session.GPU)
}
