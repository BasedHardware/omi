package sessionprivacy

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestV3SourceKeepsNeighbourAndSharedOriginal(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
    INSERT INTO queue_tenants(uid) VALUES ('owner'), ('other');
    INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
        VALUES ('owner','s','r',1,2), ('owner','n','neighbour',1,2), ('other','s','r',1,2);
    INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,result)
        VALUES ('owner','one','s',1,2,'complete','{}'), ('owner','two','s',1,2,'complete','{}'),
            ('owner','other-key','n',1,2,'complete','{"preserve":true}'),('other','one','s',1,2,'complete','{}');
    INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
        VALUES ('owner',repeat('a',64),3,'shared',ARRAY['one','other-key'],true),
            ('owner',repeat('b',64),3,'exclusive',ARRAY['two'],true);`)
	if err != nil {
		t.Fatal(err)
	}
	// A late external initialize sees the hidden source tombstone before
	// the outbox dispatches and inserts a non-inferred purge first.
	if _, err := s.pool.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','r') ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	early := noHold(func(context.Context, string, string) error { t.Fatal("unprotected erase"); return nil })
	early.AwaitSource = func(_ context.Context, uid, id string, _ time.Time) (bool, error) {
		return uid == "owner" && id == "r", nil
	}
	for range 2 {
		if _, err := s.pool.Exec(ctx, `UPDATE session_privacy_purges SET retry_at=clock_timestamp()`); err != nil {
			t.Fatal(err)
		}
		if done, err := s.Purge(ctx, early); !done || err != nil {
			t.Fatalf("late initialization %v %v", done, err)
		}
	}
	for range 2 {
		if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now().Add(-time.Minute)); err != nil {
			t.Fatal(err)
		}
	}
	var removed []string
	erase := noHold(func(_ context.Context, uid, key string) error {
		if uid != "owner" {
			return errors.New("foreign owner")
		}
		removed = append(removed, key)
		return nil
	})
	check := func(pending bool, n int) {
		t.Helper()
		var valid bool
		err := s.pool.QueryRow(ctx, `SELECT cancelled AND coalesce(v3_original_pending,false)=$1 AND coalesce(purged_count,0)=$2 FROM session_external_receipts WHERE handle='shared'`, pending, n).Scan(&valid)
		if err != nil || !valid {
			t.Fatalf("shared receipt state pending=%t n=%d: %v", pending, n, err)
		}
	}
	check(true, 0)
	process := func(passes int) {
		t.Helper()
		for range passes {
			if done, err := s.Purge(ctx, erase); !done || err != nil {
				t.Fatalf("source purge %v %v", done, err)
			}
		}
	}
	process(1)
	shared := string(session.OriginalKey(strings.Repeat("a", 64), 3))
	exclusive := string(session.OriginalKey(strings.Repeat("b", 64), 3))
	check(true, 1)
	if !slices.Equal(removed, []string{"one", exclusive, "two"}) {
		t.Fatalf("wrong keys %v", removed)
	}
	var valid bool
	err = s.pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_chunks)=2 AND
        EXISTS (SELECT FROM session_chunks WHERE uid='owner' AND chunk_key='other-key' AND result='{"preserve":true}') AND
        EXISTS (SELECT FROM session_chunks WHERE uid='other' AND chunk_key='one' AND result IS NOT NULL) AND
        NOT EXISTS(SELECT FROM sessions WHERE uid='owner' AND session_id='s')`).Scan(&valid)
	if err != nil || !valid {
		t.Fatalf("source result or neighbour changed: %v", err)
	}
	if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now().Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	if worked, err := s.Purge(ctx, erase); worked || err != nil {
		t.Fatalf("duplicate %v %v", worked, err)
	}
	check(true, 1)
	if err := s.EnqueueConversation(ctx, "owner", "neighbour"); err != nil {
		t.Fatal(err)
	}
	process(2)
	check(false, 2)
	if !slices.Equal(removed, []string{"one", exclusive, "two", shared, "other-key"}) {
		t.Fatalf("missing final erase %v", removed)
	}
}

func TestV3SourceDefersPartialUpload(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
        INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys)
        VALUES ('owner',repeat('c',64),7,'staging',ARRAY['first','second']);
        INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) VALUES ('owner',repeat('c',64),7,'first','{}');`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now().Add(-time.Minute)); err == nil {
		t.Fatal("unsettled multipart accepted")
	}
	var valid bool
	if err := s.pool.QueryRow(ctx, `SELECT NOT EXISTS (SELECT FROM session_privacy_purges) AND EXISTS (SELECT FROM session_external_parts)
        AND EXISTS (SELECT FROM session_external_receipts WHERE NOT cancelled)`).Scan(&valid); err != nil || !valid {
		t.Fatalf("partial part lost: %v", err)
	}
}

// The card can disappear while a previously leased worker is still returning text.
func TestV3SourceWaitsForLeaseAndErasesLateResult(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','source',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,
			object_generation,reservation,reserved_at,authorized_at,lease_until)
			VALUES ('owner','late','s',1,2,'reserved','gs://fixture/late',1,'1',
				statement_timestamp(),statement_timestamp(),statement_timestamp()+interval '1 minute');`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueV3Source(ctx, "owner", "source", time.Now().Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	var removed []string
	erase := noHold(func(_ context.Context, _ string, key string) error { removed = append(removed, key); return nil })
	if done, err := s.Purge(ctx, erase); err != nil || done || len(removed) != 0 {
		t.Fatalf("premature cleanup %t %v %v", done, err, removed)
	}
	// The first deadline has elapsed, but the worker renewed its lease.
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET lease_until=clock_timestamp()+interval '2 minutes' WHERE chunk_key='late';
        UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE conversation_id='source'`); err != nil {
		t.Fatal(err)
	}
	if done, err := s.Purge(ctx, erase); err != nil || !done || len(removed) != 0 {
		t.Fatalf("erased during extended lease %t %v %v", done, err, removed)
	}
	var waiting bool
	if err := s.pool.QueryRow(ctx, `SELECT retry_at>=lease_until FROM session_privacy_purges JOIN session_chunks USING(uid) WHERE conversation_id='source'`).Scan(&waiting); err != nil || !waiting {
		t.Fatalf("did not wait for renewal: %v", err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete',result='{"late":true}',settled_at=clock_timestamp(),lease_until=NULL WHERE chunk_key='late';
	    UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE conversation_id='source'`); err != nil {
		t.Fatal(err)
	}
	if done, err := s.Purge(ctx, erase); err != nil || !done || !slices.Equal(removed, []string{"late"}) {
		t.Fatalf("late cleanup %t %v %v", done, err, removed)
	}
	var gone bool
	if err := s.pool.QueryRow(ctx, `SELECT NOT EXISTS(SELECT FROM session_chunks) AND EXISTS(SELECT FROM session_privacy_purges WHERE conversation_id='source' AND finished_at IS NOT NULL)`).Scan(&gone); err != nil || !gone {
		t.Fatalf("retained late result: %v", err)
	}
}

func TestV3SourceWithoutSessionNeverBlocksUnrelatedUpload(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now().Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 5000, End: 5001}}, 120, func() error { return nil }); err != nil {
		t.Fatal(err)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 5000, End: 5001, Target: "r"}}, 120, func() error { t.Fatal("deleted target admitted"); return nil }); err == nil {
		t.Fatal("lost exact fence")
	}
}

// No ordinary job may be advanced, even when an old deletion and a new
// source happen to point into the same committed multipart receipt.
func TestV3SourceCannotAdoptEarlierDeletion(t *testing.T) {
	for _, tc := range []struct{ name, prior string }{
		{"same", "r"}, {"shared", "neighbour"}, {"account", ""},
		{"partly erased", "erased"}, {"cancelled", "cancelled"}, {"unaccounted", "missing"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
 VALUES ('owner','s','r',1,2), ('owner','n','neighbour',1,2);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,result)
 VALUES ('owner','one','s',1,2,'complete','{}'), ('owner','other-key','n',1,2,'complete','{}');
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
 VALUES ('owner',repeat('a',64),3,'shared',ARRAY['one','other-key'],true);`); err != nil {
				t.Fatal(err)
			}
			var err error
			switch tc.prior {
			case "erased":
				_, err = s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_count=1,cancelled=true; DELETE FROM session_chunks WHERE chunk_key='other-key'`)
			case "missing":
				_, err = s.pool.Exec(ctx, `DELETE FROM session_chunks WHERE chunk_key='other-key'`)
			case "cancelled":
				_, err = s.pool.Exec(ctx, `UPDATE session_external_receipts SET cancelled=true`)
			default:
				_, err = s.pool.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id,enqueued_at,retry_at) VALUES ('owner',$1,now()-interval '1 day',now()+interval '1 day')`, tc.prior)
			}
			if err != nil {
				t.Fatal(err)
			}
			if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now()); err == nil {
				t.Fatal("historical deletion was adopted")
			}
			var untouched bool
			if err := s.pool.QueryRow(ctx, `SELECT NOT EXISTS(SELECT FROM session_privacy_purges WHERE retry_at<=now() OR v3_source OR fenced_at IS NOT NULL)
 AND NOT EXISTS(SELECT FROM sessions WHERE deleted_at IS NOT NULL)
 AND EXISTS(SELECT FROM session_external_receipts WHERE v3_original_pending IS NULL AND cancelled=$1)
 AND EXISTS(SELECT FROM session_chunks WHERE chunk_key='one' AND result IS NOT NULL)`, tc.prior == "erased" || tc.prior == "cancelled").Scan(&untouched); err != nil || !untouched {
				t.Fatalf("changed old state: %v", err)
			}
		})
	}
}

func TestV3SourceCannotSupersedeAccountWipeWithoutReceipts(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
       INSERT INTO session_privacy_purges(uid) VALUES ('owner')`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueV3Source(ctx, "owner", "r", time.Now()); err == nil {
		t.Fatal("overlapping wipe")
	}
	var rows int
	if err := s.pool.QueryRow(ctx, `SELECT count(*) FROM session_privacy_purges`).Scan(&rows); err != nil || rows != 1 {
		t.Fatalf("overlap: %d %v", rows, err)
	}
}
