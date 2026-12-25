package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"maps"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var syncOffAt = time.Date(2026, 12, 25, 0, 0, 0, 0, time.UTC)

func syncOff() Notice {
	return Notice{UID: "owner", Revision: syncOffAt, PurgeStaging: true}
}

// openAcceptedAudio gives one owner a chunk in every state that a switch-off can meet.
func openAcceptedAudio(t *testing.T) Store {
	t.Helper()
	s := openTestStore(t)
	if _, err := s.pool.Exec(t.Context(), `
		INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,dirty_since,last_result_at)
			VALUES ('owner','s',1,20,1,now()-interval '1 hour',now()-interval '1 hour'),('other','s',1,20,0,NULL,NULL);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation)
			VALUES ('owner','queued','s',1,2,'pending','gpu','gs://fixture/a',1),
			       ('other','spoken','s',1,2,'complete','gpu','gs://fixture/b',1);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,ready_at,allowance_deadline)
			VALUES ('owner','held','s',2,3,'pending','gpu','gs://fixture/c',1,'infinity',now()+interval '7 days');
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
			reservation,reserved_at,authorized_at,lease_until,result,paid)
			VALUES ('owner','sent','s',3,4,'reserved','soniox','gs://fixture/d',1,'1',now(),now(),now()+interval '1 minute','{"text":"kept"}',true);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
			reservation,reserved_at,authorized_at,settled_at,result,result_revision)
			VALUES ('owner','unpublished','s',4,5,'complete','soniox','gs://fixture/e',1,'2',now(),now(),now(),'{"text":"kept"}',1);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,settled_at)
			VALUES ('owner','expired','s',5,6,'failed','gpu','gs://fixture/f',1,now());
		INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys) VALUES ('owner',repeat('u',64),1,'h','{part}');
		INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) VALUES ('owner',repeat('u',64),1,'part','{}')`); err != nil {
		t.Fatal(err)
	}
	return s
}

// audioLeft runs the cleanup until it is idle and lists the audio it removed and the audio it kept.
func (s Store) audioLeft(t *testing.T) (removed, kept []string) {
	t.Helper()
	seen := map[string]bool{}
	remove := func(_ context.Context, uid, key string) error {
		if uid != "owner" {
			t.Errorf("erased %s/%s", uid, key)
		}
		seen[key] = true
		return nil
	}
	if _, err := s.pool.Exec(t.Context(), "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		t.Fatal(err)
	}
	for range 12 {
		if _, err := s.Purge(t.Context(), noHold(remove)); err != nil {
			t.Fatal(err)
		}
	}
	rows, err := s.pool.Query(t.Context(), "SELECT chunk_key FROM session_chunks WHERE uid='owner' AND object_uri IS NOT NULL ORDER BY 1")
	if err != nil {
		t.Fatal(err)
	}
	if kept, err = pgx.CollectRows(rows, pgx.RowTo[string]); err != nil {
		t.Fatal(err)
	}
	return slices.Sorted(maps.Keys(seen)), kept
}

func (s Store) states(t *testing.T) map[string]string {
	t.Helper()
	rows, err := s.pool.Query(t.Context(), "SELECT chunk_key,state||CASE WHEN result IS NULL THEN '' ELSE '+text' END FROM session_chunks WHERE uid='owner'")
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]string{}
	var key, state string
	if _, err = pgx.ForEachRow(rows, []any{&key, &state}, func() error { got[key] = state; return nil }); err != nil {
		t.Fatal(err)
	}
	return got
}

// Cloud sync off stops keeping audio. It does not stop the transcription of audio the server already accepted.
func TestCloudSyncOffKeepsAcceptedAudioUntilItIsTranscribed(t *testing.T) {
	s := openAcceptedAudio(t)
	ctx := t.Context()
	accepted := map[string]string{"queued": "pending", "held": "pending", "sent": "reserved+text", "unpublished": "complete+text", "expired": "failed"}
	for range 2 { // a repeated notice changes nothing
		if err := s.Apply(ctx, syncOff()); err != nil {
			t.Fatal(err)
		}
		if got := s.states(t); !maps.Equal(got, accepted) {
			t.Fatalf("switching off changed accepted audio: %v", got)
		}
	}
	if keys := withheldKeys(t, s); len(keys) != 0 {
		t.Fatalf("withheld %v", keys)
	}
	if refused, err := s.PublicationRefused(ctx, "owner", "s"); err != nil || refused {
		t.Fatalf("publication refused = %t, %v", refused, err)
	}
	targets, err := s.PublicationTargets(ctx, time.Now(), 10)
	if err != nil || !slices.Contains(targets, PublicationTarget{"owner", "s"}) {
		t.Fatalf("publication targets = %v, %v", targets, err)
	}
	// Only transcribed audio goes, with the part of an upload that never finished.
	removed, kept := s.audioLeft(t)
	if !slices.Equal(removed, []string{"part", "unpublished"}) || !slices.Equal(kept, []string{"expired", "held", "queued", "sent"}) {
		t.Fatalf("removed %v, kept %v", removed, kept)
	}
	if got := s.states(t); !maps.Equal(got, accepted) {
		t.Fatalf("the cleanup changed accepted audio: %v", got)
	}

	// A settlement that raced the notice is found by the next refresh of the same revision.
	if _, err = s.pool.Exec(ctx, "UPDATE session_chunks SET state='complete',settled_at=now(),lease_until=NULL WHERE chunk_key='sent'"); err != nil {
		t.Fatal(err)
	}
	if err = s.Apply(ctx, syncOff()); err != nil {
		t.Fatal(err)
	}
	if removed, _ = s.audioLeft(t); !slices.Equal(removed, []string{"sent"}) {
		t.Fatalf("removed %v after a late settlement", removed)
	}
}

func TestCloudSyncOffRefusesNewUploadsUntilItIsOn(t *testing.T) {
	s := openAcceptedAudio(t)
	upload := func() (stored bool, err error) {
		err = s.Admit(t.Context(), "owner", []Capture{{Start: 1000, End: 1001}}, 120, func() error { stored = true; return nil })
		return stored, err
	}
	if err := s.Apply(t.Context(), syncOff()); err != nil {
		t.Fatal(err)
	}
	if stored, err := upload(); stored || !errors.Is(err, session.ErrOwnerRefused) {
		t.Fatalf("upload with cloud sync off: stored %t, %v", stored, err)
	}
	if err := s.Apply(t.Context(), Notice{UID: "owner", Revision: syncOffAt.Add(time.Second)}); err != nil {
		t.Fatal(err)
	}
	if stored, err := upload(); !stored || err != nil {
		t.Fatalf("upload with cloud sync on again: stored %t, %v", stored, err)
	}
	// Off and on again leaves the audio that still waits, and an upload that can now finish.
	if removed, kept := s.audioLeft(t); !slices.Equal(removed, []string{"unpublished"}) || !slices.Equal(kept, []string{"expired", "held", "queued", "sent"}) {
		t.Fatalf("removed %v, kept %v", removed, kept)
	}
}

// A phone can send erased audio again in an upload that never finishes. The erased chunk does not name that
// copy, so the cleanup of the upload has to take it.
func TestErasedChunkDoesNotKeepTheCopyOfAnUnfinishedUpload(t *testing.T) {
	for name, tc := range map[string]struct {
		object any
		want   []string
	}{"erased": {nil, []string{"part", "unpublished"}}, "still there": {"gs://fixture/part", []string{"unpublished"}}} {
		t.Run(name, func(t *testing.T) {
			s := openAcceptedAudio(t)
			if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,settled_at)
				VALUES ('owner','part','s',6,7,'failed','gpu',$1::text,CASE WHEN $1::text IS NOT NULL THEN 1 END,now())`, tc.object); err != nil {
				t.Fatal(err)
			}
			if err := s.Apply(t.Context(), syncOff()); err != nil {
				t.Fatal(err)
			}
			if removed, _ := s.audioLeft(t); !slices.Equal(removed, tc.want) {
				t.Fatalf("removed %v, want %v", removed, tc.want)
			}
		})
	}
}

// A deletion wins over the accepted audio at once, whether it follows the switch or arrives with it.
func TestDeletionAfterCloudSyncOffErasesEverything(t *testing.T) {
	for name, erase := range map[string]func(Store) error{
		"account": func(s Store) error {
			return s.Apply(t.Context(), Notice{UID: "owner", Revision: syncOffAt.Add(time.Second), Refused: true, Deleting: true})
		},
		"conversation": func(s Store) error {
			if _, err := s.pool.Exec(t.Context(), "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE lease_until IS NOT NULL"); err != nil {
				return err
			}
			return s.EnqueueConversation(t.Context(), "owner", "s")
		},
	} {
		t.Run(name, func(t *testing.T) {
			s := openAcceptedAudio(t)
			if err := s.Apply(t.Context(), syncOff()); err != nil {
				t.Fatal(err)
			}
			if err := erase(s); err != nil {
				t.Fatal(err)
			}
			if removed, kept := s.audioLeft(t); len(removed) == 0 || len(kept) != 0 || len(s.states(t)) != 0 {
				t.Fatalf("removed %v, kept %v, rows %v", removed, kept, s.states(t))
			}
		})
	}
	// Encryption still ends the accepted work.
	s := openAcceptedAudio(t)
	for _, notice := range []Notice{syncOff(), {UID: "owner", Revision: syncOffAt.Add(time.Second), Refused: true, PurgeStaging: true}} {
		if err := s.Apply(t.Context(), notice); err != nil {
			t.Fatal(err)
		}
	}
	want := map[string]string{"queued": "failed", "held": "failed", "sent": "failed", "unpublished": "complete", "expired": "failed"}
	if got := s.states(t); !maps.Equal(got, want) {
		t.Fatalf("end-to-end encryption left %v", got)
	}
}

// Without the account's answer nothing is allowed. Cloud sync off alone waits for it, and a grace period is
// refused at once without the audio cleanup, which the next refresh adds.
func TestRefreshWithoutAnAccountAnswer(t *testing.T) {
	for name, tc := range map[string]struct {
		reason string
		stored bool
	}{
		"cloud sync off alone waits for the account": {},
		"a deletion grace is refused at once":        {reason: "go_deletion_refused", stored: true},
	} {
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			var reads atomic.Int32
			docs := docstoretest.OpenAccounted(t, docstore.Accounting{Enabled: func(ctx context.Context) bool {
				if reads.Add(1) == 2 { // The projection is read first, then the account.
					<-ctx.Done()
				}
				return false
			}})
			key := fmt.Sprintf("%x", sha256.Sum256([]byte("owner")))
			flags := map[string]any{"go_owner_key": key, "go_revision": syncOffAt, "go_user_refused": true, "go_sync_off": true}
			if tc.reason != "" {
				flags[tc.reason] = true
			}
			if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(t.Context(), flags); err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
			defer cancel()
			if err := s.refreshOwner(ctx, docs.Store, "owner"); (err == nil) != tc.stored {
				t.Fatal(err)
			}
			var refused, purge bool
			err := s.pool.QueryRow(t.Context(), "SELECT refused,purge_staging FROM session_owner_privacy WHERE uid='owner'").Scan(&refused, &purge)
			if tc.stored && (err != nil || !refused || purge) || !tc.stored && !errors.Is(err, pgx.ErrNoRows) {
				t.Fatalf("refused %t, keeps no audio %t, %v", refused, purge, err)
			}
			if reads.Load() != 2 {
				t.Fatalf("%d reads, want the projection and the account", reads.Load())
			}
		})
	}
}

// The refresh reads the same authority as the push and must reach the same decision.
func TestRefreshTellsCloudSyncOffFromOtherRefusals(t *testing.T) {
	encrypted := map[string]any{"data_protection_level": "e2ee", "private_cloud_sync_enabled": false}
	for name, tc := range map[string]struct {
		flags          map[string]any
		account        map[string]any // Only cloud sync is off when it is nil.
		refused, purge bool
		invalid        bool
	}{
		"cloud sync off":                {flags: map[string]any{"go_user_refused": true, "go_sync_off": true}, purge: true},
		"encryption":                    {flags: map[string]any{"go_user_refused": true, "go_sync_off": false}, refused: true, purge: true},
		"older writer without a reason": {flags: map[string]any{"go_user_refused": true}, refused: true, purge: true},
		"off, then a deletion grace":    {flags: map[string]any{"go_user_refused": true, "go_sync_off": true, "go_deletion_refused": true}, refused: true},
		"encryption in a grace":         {flags: map[string]any{"go_user_refused": true, "go_deletion_refused": true}, refused: true, purge: true},
		"off during a cleanup":          {flags: map[string]any{"go_user_refused": true, "go_sync_off": true, "purging": true}, refused: true},
		"off, then deleted":             {flags: map[string]any{"go_user_refused": true, "go_sync_off": true, "go_deleting": true}, refused: true},
		"a reason without a refusal":    {flags: map[string]any{"go_user_refused": false, "go_sync_off": true}},
		"malformed reason":              {flags: map[string]any{"go_user_refused": true, "go_sync_off": "true"}, invalid: true},
		// A Python server without go_sync_off changed the account and left the old reason behind.
		"stale reason, encryption":            {flags: map[string]any{"go_user_refused": true, "go_sync_off": true}, account: encrypted, refused: true, purge: true},
		"stale reason, encryption in a grace": {flags: map[string]any{"go_user_refused": true, "go_sync_off": true, "go_deletion_refused": true}, account: encrypted, refused: true, purge: true},
		"stale reason, moving to encryption": {flags: map[string]any{"go_user_refused": true, "go_sync_off": true},
			account: map[string]any{"data_protection_level": "enhanced", "migration_status": map[string]any{"status": "running"}}, refused: true, purge: true},
		"stale reason, no account": {flags: map[string]any{"go_user_refused": true, "go_sync_off": true}, account: map[string]any{}, refused: true, purge: true},
	} {
		t.Run(name, func(t *testing.T) {
			s := openAcceptedAudio(t)
			docs := docstoretest.Open(t)
			key := fmt.Sprintf("%x", sha256.Sum256([]byte("owner")))
			tc.flags["go_owner_key"], tc.flags["go_revision"] = key, syncOffAt
			if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(t.Context(), tc.flags); err != nil {
				t.Fatal(err)
			}
			if tc.account == nil {
				tc.account = map[string]any{"private_cloud_sync_enabled": false}
			}
			if len(tc.account) > 0 {
				if _, err := docs.Raw.Collection("users").Doc("owner").Set(t.Context(), tc.account); err != nil {
					t.Fatal(err)
				}
			}
			if err := s.refreshOwner(t.Context(), docs.Store, "owner"); (err != nil) != tc.invalid {
				t.Fatal(err)
			}
			var refused, purge bool
			err := s.pool.QueryRow(t.Context(), "SELECT refused,purge_staging FROM session_owner_privacy WHERE uid='owner'").Scan(&refused, &purge)
			if tc.invalid {
				if !errors.Is(err, pgx.ErrNoRows) {
					t.Fatalf("a malformed flag was stored: %v", err)
				}
				return
			}
			if err != nil || refused != tc.refused || purge != tc.purge {
				t.Fatalf("refused %t, keeps no audio %t, %v; want %t, %t", refused, purge, err, tc.refused, tc.purge)
			}
		})
	}
}
