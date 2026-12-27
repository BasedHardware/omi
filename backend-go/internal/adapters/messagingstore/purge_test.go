package messagingstore_test

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPurgeAndInboundWriterSerializeOnTheIdentity(t *testing.T) {
	t.Parallel()
	for _, writerFirst := range []bool{true, false} {
		t.Run(fmt.Sprintf("writer-first=%t", writerFirst), func(t *testing.T) {
			t.Parallel()
			b := docstoretest.Open(t)
			c := identityOf("identity-test-race")
			seedIdentity(t, b, "identity-test-race", cutoff, nil)
			root, err := docstore.Doc("channel_identities", "identity-test-race")
			if err != nil {
				t.Fatal(err)
			}
			marked := errors.New("identity cleanup in progress")
			writer := func() error {
				return b.Store.InTree(t.Context(), root, func(tree *docstore.Tree) error {
					var identity map[string]any
					found, err := tree.Root(&identity)
					if err != nil {
						return err
					}
					if !found {
						return errors.New("identity missing")
					}
					// The same mark check and timestamp update as Python's enqueue.
					if identity["cleanup_pending"] == true {
						return marked
					}
					return tree.Update(map[string]any{"last_inbound_at": now})
				})
			}
			calls := 0
			s := messagingstore.Store{Docs: treeProbe{Store: b.Store, before: func() error {
				calls++
				if writerFirst && calls == 1 {
					return writer()
				}
				if !writerFirst && calls == 2 {
					err := writer()
					if err == nil {
						return errors.New("writer entered a marked identity")
					}
					if !errors.Is(err, marked) {
						return fmt.Errorf("writer on marked identity: %w", err)
					}
				}
				return nil
			}}}
			want := messagingmaint.Removed
			if writerFirst {
				want = messagingmaint.KeptRecent
			}
			if got, err := s.Remove(t.Context(), guard(t), c, cut); err != nil || got != want {
				t.Fatalf("purge = %s, %v, want %s", got, err, want)
			}
			if got := b.Exists(t, c.Path); got != writerFirst {
				t.Fatalf("identity exists = %t, want %t", got, writerFirst)
			}
		})
	}
}

func TestTwoPurgesOfTheSameTreeRemoveItOnce(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	c := identityOf("identity-test-race")
	seedIdentity(t, b, "identity-test-race", cutoff, nil)
	seedRow(t, b, "identity-test-race", "row-test-old", "pending", nil)
	s := messagingstore.Store{Docs: b.Store}

	type result struct {
		got messagingmaint.Disposition
		err error
	}
	start := make(chan struct{})
	results := make(chan result, 2)
	for range cap(results) {
		go func() {
			<-start
			got, err := s.Remove(t.Context(), guard(t), c, cut)
			results <- result{got, err}
		}()
	}
	close(start)
	outcomes := make([]messagingmaint.Disposition, 0, cap(results))
	for range cap(results) {
		r := <-results
		if r.err != nil {
			t.Error(r.err)
		}
		outcomes = append(outcomes, r.got)
	}
	slices.Sort(outcomes)
	if !slices.Equal(outcomes, []messagingmaint.Disposition{messagingmaint.Gone, messagingmaint.Removed}) {
		t.Fatalf("overlapping removals: %v", outcomes)
	}
	if left := documents(t, b); len(left) != 0 {
		t.Fatalf("documents left = %v", left)
	}
}

func TestPurgeRetryAfterAnUncommittedPage(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	c := identityOf("identity-test-pages")
	seedIdentity(t, b, "identity-test-pages", cutoff, nil)
	// A page holds at most 200 descendants. The first row also has a child.
	for i := range 201 {
		seed(t, b, fmt.Sprintf("%s/inbox/row-%03d", c.Path, i), map[string]any{"status": "pending"})
	}
	nested := c.Path + "/inbox/row-000/details/leaf"
	seed(t, b, nested, map[string]any{"status": "pending"})
	orphan := c.Path + "/inbox/row-999/details/leaf"
	seed(t, b, orphan, map[string]any{"status": "pending"})

	// Commit the mark and one full page. Cancel the next transaction after its writes
	// have been staged. The first page stays deleted and every write in the second rolls back.
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	calls := 0
	s := messagingstore.Store{Docs: treeProbe{Store: b.Store,
		before: func() error {
			calls++
			return nil
		},
		finish: func() error {
			if calls == 3 {
				cancel()
				return ctx.Err()
			}
			return nil
		},
	}}
	if _, err := s.Remove(ctx, guard(t), c, cut); !errors.Is(err, context.Canceled) {
		t.Fatalf("interrupted purge = %v, want canceled", err)
	}
	snapshot, err := b.Raw.Doc(c.Path).Get(t.Context())
	if err != nil || snapshot.Data()["cleanup_pending"] != true {
		t.Fatalf("interrupted purge lost its mark: %v", err)
	}
	want := []string{c.Path, c.Path + "/inbox/row-199", c.Path + "/inbox/row-200", orphan}
	if got := documents(t, b); !slices.Equal(got, want) {
		t.Fatalf("after rollback = %v, want %v", got, want)
	}

	s = messagingstore.Store{Docs: b.Store}
	for _, want := range []messagingmaint.Disposition{messagingmaint.Removed, messagingmaint.Gone} {
		if got, err := s.Remove(t.Context(), guard(t), c, cut); err != nil || got != want {
			t.Fatalf("retry = %s, %v, want %s", got, err, want)
		}
	}
	if left := documents(t, b); len(left) != 0 {
		t.Fatalf("documents left = %v", left)
	}
}

func TestPurgeKeepsDeliveryClaimedAfterMark(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	c := identityOf("sender")
	seedIdentity(t, b, "sender", cutoff, nil)
	seedRow(t, b, "sender", "message", "pending", nil)
	calls := 0
	s := messagingstore.Store{Docs: treeProbe{Store: b.Store, before: func() error {
		calls++
		if calls == 2 {
			seedRow(t, b, "sender", "message", "running", nil)
		}
		return nil
	}}}
	if got, err := s.Remove(t.Context(), guard(t), c, cut); err != nil || got != messagingmaint.KeptRunning {
		t.Fatalf("purge: %s, %v", got, err)
	}
	if !b.Exists(t, c.Path) || !b.Exists(t, c.Path+"/inbox/message") {
		t.Fatal("lost reconciliation evidence")
	}
	seedRow(t, b, "sender", "message", "done", map[string]any{"done_at": now})
	if got, err := s.Remove(t.Context(), guard(t), c, cut); err != nil || got != messagingmaint.Removed {
		t.Fatalf("resume: %s, %v", got, err)
	}
}
