package sessionprivacy

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestPurgeKeepsRowsUntilObjectsAreGoneAndFencesReplay(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
			VALUES ('owner','s','conv',1,2),('owner','s2','keep',100,101),('other','s','conv',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
			VALUES ('owner','chunk','s',1,2,'pending'),('owner','keep','s2',100,101,'pending'),
			       ('other','chunk','s',1,2,'pending');
	`); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
			t.Fatal(err)
		}
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 1, End: 2}}, 0, func() error {
		t.Fatal("targetless capture admitted before the deletion range was known")
		return nil
	}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("admission before purge = %v", err)
	}
	verify := func(context.Context, string, string) (bool, error) {
		t.Fatal("trusted post-commit deletion must not need rediscovery")
		return false, nil
	}
	var removed []string
	storageDown := errors.New("synthetic storage failure")
	remove := func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		if len(removed) == 1 {
			return storageDown
		}
		return nil
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || err != nil {
		t.Fatalf("fence: %t %v", worked, err)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 100, End: 101}}, 0, func() error { return nil }); err != nil {
		t.Fatalf("admission outside the fenced range = %v", err)
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || !errors.Is(err, storageDown) {
		t.Fatalf("failed deletion: %t %v", worked, err)
	}
	assertPurgeRows(t, s, 3)
	if _, err := s.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		t.Fatal(err)
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || err != nil {
		t.Fatalf("retried deletion: %t %v", worked, err)
	}
	assertPurgeRows(t, s, 2)
	if !slices.Equal(removed, []string{"owner/chunk", "owner/chunk"}) {
		t.Fatalf("object prefixes: %v", removed)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 1, End: 2}}, 0, func() error {
		t.Fatal("deleted capture restaged")
		return nil
	}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("admission = %v", err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	if age, err := s.OldestPendingAge(ctx); age != 0 || err != nil {
		t.Fatalf("pending purge age = %v, %v", age, err)
	}
}

func TestDeletingNoticeQueuesOwnerWithoutSessionRows(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	n := Notice{UID: "owner", Revision: time.Unix(1234, 0), Deleting: true, Refused: true}
	for range 2 {
		if err := s.Apply(ctx, n); err != nil {
			t.Fatal(err)
		}
	}
	var removed []string
	remove := func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		return nil
	}
	for range 2 {
		if worked, err := s.Purge(ctx, remove, nil); !worked || err != nil {
			t.Fatalf("account purge: %t %v", worked, err)
		}
	}
	if worked, err := s.Purge(ctx, remove, nil); worked || err != nil || !slices.Equal(removed, []string{"owner/"}) {
		t.Fatalf("purge repeated: %t %v %v", worked, err, removed)
	}
}

func assertPurgeRows(t *testing.T, s Store, want int) {
	t.Helper()
	var sessions, chunks int
	err := s.pool.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM sessions),(SELECT count(*) FROM session_chunks)").Scan(&sessions, &chunks)
	if err != nil || sessions != want || chunks != want {
		t.Fatalf("rows = sessions %d, chunks %d, error %v", sessions, chunks, err)
	}
}
