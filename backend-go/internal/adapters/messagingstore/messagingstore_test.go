package messagingstore_test

import (
	"errors"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

var (
	now    = time.Date(2026, 12, 10, 21, 17, 0, 0, time.UTC)
	cutoff = now.Add(-30 * 24 * time.Hour)
	cut    = messagingmaint.Cut{Now: now, Cutoff: cutoff}
)

func guard(t *testing.T) queue.Guarded {
	t.Helper()
	return queuetest.Guarded(t, messagingmaint.Tenant, "messaging_cleanup:test")
}

func outcomeOf(t *testing.T, err error) queue.Outcome {
	t.Helper()
	classified, ok := errors.AsType[queue.Classified](err)
	if !ok {
		t.Fatalf("the adapter returned an unclassified error: %v", err)
	}
	return classified.Outcome()
}

func seedProof(t *testing.T, b docstoretest.Bench, id, owner string, expires time.Time) {
	t.Helper()
	seed(t, b, "channel_link_proofs/"+id, map[string]any{"uid": owner, "channel": "loopback", "provider": "fake", "kind": "token", "expires_at": expires})
	seed(t, b, "users/"+owner+"/channel_link_proofs/"+id, map[string]any{"expires_at": expires})
}

func seedIdentity(t *testing.T, b docstoretest.Bench, id string, lastInbound time.Time, extra map[string]any) {
	t.Helper()
	fields := map[string]any{"channel": "loopback", "provider": "fake", "active": false, "last_inbound_at": lastInbound}
	maps.Copy(fields, extra)
	seed(t, b, "channel_identities/"+id, fields)
}

func seedRow(t *testing.T, b docstoretest.Bench, identity, id, status string, extra map[string]any) {
	t.Helper()
	fields := map[string]any{"status": status, "created_at": cutoff.Add(-time.Hour), "channel": "loopback", "provider": "fake"}
	maps.Copy(fields, extra)
	seed(t, b, "channel_identities/"+identity+"/inbox/"+id, fields)
}

func page(t *testing.T, s messagingstore.Store, pass messagingmaint.Pass, after messagingmaint.Cursor, limit int) []messagingmaint.Candidate {
	t.Helper()
	rows, err := s.Candidates(t.Context(), guard(t), messagingmaint.Query{Pass: pass, Cut: cut, After: after, Limit: limit})
	if err != nil {
		t.Fatalf("candidates of %s: %v", pass, err)
	}
	return rows
}

func paths(rows []messagingmaint.Candidate) []string {
	out := make([]string, 0, len(rows))
	for _, row := range rows {
		out = append(out, row.Path)
	}
	return out
}

func TestCandidatesAreOldestFirstAndResumeFromACursor(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	// Two proofs share an expiry, so the path breaks the tie; one has not expired.
	seedProof(t, b, "proof-test-c", "uid-test-a", now.Add(-time.Minute))
	seedProof(t, b, "proof-test-a", "uid-test-a", now.Add(-time.Hour))
	seedProof(t, b, "proof-test-b", "uid-test-b", now.Add(-time.Hour))
	seedProof(t, b, "proof-test-d", "uid-test-a", now)
	seedProof(t, b, "proof-test-live", "uid-test-a", now.Add(time.Second))
	first := page(t, s, messagingmaint.PassProofs, messagingmaint.Cursor{}, 2)
	if got := paths(first); !slices.Equal(got, []string{"channel_link_proofs/proof-test-a", "channel_link_proofs/proof-test-b"}) {
		t.Fatalf("first page = %v", got)
	}
	if first[0].Owner != "uid-test-a" || first[1].Owner != "uid-test-b" || !first[0].At.Equal(now.Add(-time.Hour)) {
		t.Fatalf("facts: %+v", first)
	}
	last := first[len(first)-1]
	rest := page(t, s, messagingmaint.PassProofs, messagingmaint.Cursor{At: last.At, Path: last.Path}, 10)
	if got := paths(rest); !slices.Equal(got, []string{"channel_link_proofs/proof-test-c", "channel_link_proofs/proof-test-d"}) {
		t.Fatalf("after the cursor = %v, want the two later expired proofs and never the live one", got)
	}
	// A later run resumes from a time alone, which includes every row of that time.
	resumed := page(t, s, messagingmaint.PassProofs, messagingmaint.Cursor{At: last.At}, 10)
	if got := paths(resumed); !slices.Equal(got, slices.Concat(paths(first), paths(rest))) {
		t.Fatalf("from the tied time = %v, want both tied proofs and the later ones", got)
	}
	resumed = page(t, s, messagingmaint.PassProofs, messagingmaint.Cursor{At: last.At.Add(time.Microsecond)}, 10)
	if got := paths(resumed); !slices.Equal(got, paths(rest)) {
		t.Fatalf("from just after the tied time = %v, want the later proofs", got)
	}
}

func TestEachPassScansOnlyWhatItsStoredFilterMatches(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedIdentity(t, b, "identity-test-silent", cutoff, nil)
	seedIdentity(t, b, "identity-test-recent", cutoff.Add(time.Second), nil)
	seedIdentity(t, b, "identity-test-active", cutoff.Add(-time.Hour), map[string]any{"active": true, "uid": "uid-test-a"})
	seedIdentity(t, b, "identity-test-linked", cutoff.Add(-2*time.Hour), map[string]any{"uid": "uid-test-a"})
	seedRow(t, b, "identity-test-active", "row-test-done", "done", map[string]any{"done_at": cutoff})
	seedRow(t, b, "identity-test-active", "row-test-fresh", "done", map[string]any{"done_at": cutoff.Add(time.Second)})
	seedRow(t, b, "identity-test-active", "row-test-pending", "pending", nil)
	seed(t, b, "users/uid-test-a/inbox/row-test-foreign", map[string]any{"status": "done", "done_at": cutoff.Add(-time.Hour)})
	seed(t, b, "users/uid-test-a/channel_waitlist/imessage", map[string]any{"expires_at": now})
	seed(t, b, "users/uid-test-b/channel_waitlist/imessage", map[string]any{"expires_at": now.Add(time.Second)})

	identities := page(t, s, messagingmaint.PassIdentities, messagingmaint.Cursor{}, 10)
	if got := paths(identities); !slices.Equal(got, []string{"channel_identities/identity-test-linked", "channel_identities/identity-test-silent"}) {
		t.Fatalf("identities = %v", got)
	}
	if !identities[0].Linked || identities[0].Active || identities[1].Linked {
		t.Fatalf("identity facts: %+v", identities)
	}
	inbox := page(t, s, messagingmaint.PassInbox, messagingmaint.Cursor{}, 10)
	wantInbox := []string{"users/uid-test-a/inbox/row-test-foreign", "channel_identities/identity-test-active/inbox/row-test-done"}
	if got := paths(inbox); !slices.Equal(got, wantInbox) || inbox[1].Status != "done" {
		t.Fatalf("inbox = %v (the rule, not the scan, keeps the foreign row)", got)
	}
	if got := paths(page(t, s, messagingmaint.PassWaitlist, messagingmaint.Cursor{}, 10)); !slices.Equal(got, []string{"users/uid-test-a/channel_waitlist/imessage"}) {
		t.Fatalf("waitlist = %v", got)
	}
}

func TestProofAndWaitlistOfADeletingOwnerAreKeptAndCounted(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedProof(t, b, "proof-test-a", "uid-test-a", now)
	seedProof(t, b, "proof-test-b", "uid-test-b", now)
	seed(t, b, "users/uid-test-a/channel_waitlist/imessage", map[string]any{"expires_at": now})
	seed(t, b, "users/uid-test-b/channel_waitlist/imessage", map[string]any{"expires_at": now})
	b.Mark(t, "uid-test-b", map[string]any{"wipe_status": "running"})

	remove := func(c messagingmaint.Candidate) messagingmaint.Disposition {
		got, err := s.Remove(t.Context(), guard(t), c, cut)
		if err != nil {
			t.Fatalf("remove %s: %v", c.Path, err)
		}
		return got
	}
	proofOf := func(id, owner string) messagingmaint.Candidate {
		return messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/" + id, At: now, Owner: owner}
	}
	waitlistOf := func(owner string) messagingmaint.Candidate {
		return messagingmaint.Candidate{Pass: messagingmaint.PassWaitlist, Path: "users/" + owner + "/channel_waitlist/imessage", At: now, Owner: owner}
	}
	if got := remove(proofOf("proof-test-a", "uid-test-a")); got != messagingmaint.Removed {
		t.Errorf("live owner's proof: %s", got)
	}
	if got := remove(waitlistOf("uid-test-a")); got != messagingmaint.Removed {
		t.Errorf("live owner's waitlist entry: %s", got)
	}
	if got := remove(proofOf("proof-test-b", "uid-test-b")); got != messagingmaint.KeptOwnerDeleting {
		t.Errorf("deleting owner's proof: %s", got)
	}
	if got := remove(waitlistOf("uid-test-b")); got != messagingmaint.KeptOwnerDeleting {
		t.Errorf("deleting owner's waitlist entry: %s", got)
	}
	want := []string{
		"account_deletions/uid-test-b", "channel_link_proofs/proof-test-b",
		"users/uid-test-b/channel_link_proofs/proof-test-b", "users/uid-test-b/channel_waitlist/imessage",
	}
	if got := documents(t, b); !slices.Equal(got, want) {
		t.Fatalf("documents left = %v, want only the deleting owner's rows", got)
	}
	// A cancelled deletion gives the rows back to the cleanup.
	b.Mark(t, "uid-test-b", map[string]any{"wipe_status": "cancelled"})
	if got := remove(proofOf("proof-test-b", "uid-test-b")); got != messagingmaint.Removed {
		t.Errorf("after the deletion was cancelled: %s", got)
	}
}

func TestAProofWithoutAUsableOwnerIsKeptAsMalformed(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seed(t, b, "channel_link_proofs/proof-test-1", map[string]any{"expires_at": now})
	for _, owner := range []string{"", "a/b", ".."} {
		c := messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/proof-test-1", At: now, Owner: owner}
		got, err := s.Remove(t.Context(), guard(t), c, cut)
		if err != nil || got != messagingmaint.KeptMalformed {
			t.Errorf("owner %q: %s, %v", owner, got, err)
		}
	}
	if !b.Exists(t, "channel_link_proofs/proof-test-1") {
		t.Fatal("a proof with no usable owner was deleted")
	}
}

func identityOf(id string) messagingmaint.Candidate {
	return messagingmaint.Candidate{Pass: messagingmaint.PassIdentities, Path: "channel_identities/" + id, At: cutoff}
}

func TestPurgeRechecksTheIdentityAndRemovesItsWholeSubtree(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedIdentity(t, b, "identity-test-silent", cutoff, nil)
	seedRow(t, b, "identity-test-silent", "row-test-pending", "pending", nil)
	seedRow(t, b, "identity-test-silent", "row-test-done", "done", map[string]any{"done_at": now})
	seed(t, b, "channel_identities/identity-test-silent/inbound_chat_heads/chat-test", map[string]any{"provider_message_id": "m"})
	// Facts that changed since the scan, or that only the store can see.
	seedIdentity(t, b, "identity-test-woke", now, nil)
	seedIdentity(t, b, "identity-test-linked", cutoff, map[string]any{"uid": "uid-test-a"})
	seedIdentity(t, b, "identity-test-busy", cutoff, nil)
	seedRow(t, b, "identity-test-busy", "row-test-running", "running", nil)

	want := map[string]messagingmaint.Disposition{
		"identity-test-silent": messagingmaint.Removed, "identity-test-woke": messagingmaint.KeptRecent,
		"identity-test-linked": messagingmaint.KeptLinked, "identity-test-busy": messagingmaint.KeptRunning,
		"identity-test-missing": messagingmaint.Gone,
	}
	for id, expected := range want {
		got, err := s.Remove(t.Context(), guard(t), identityOf(id), cut)
		if err != nil || got != expected {
			t.Errorf("%s: %s, %v; want %s", id, got, err, expected)
		}
	}
	left := []string{
		"channel_identities/identity-test-busy", "channel_identities/identity-test-busy/inbox/row-test-running",
		"channel_identities/identity-test-linked", "channel_identities/identity-test-woke",
	}
	if got := documents(t, b); !slices.Equal(got, left) {
		t.Fatalf("documents left = %v, want %v", got, left)
	}
	snapshot, err := b.Raw.Doc("channel_identities/identity-test-busy").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, marked := snapshot.Data()["cleanup_pending"]; marked {
		t.Fatal("an identity that was kept must not be marked")
	}
}

func TestAnInterruptedPurgeIsFinishedByTheNextCall(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	// What a purge leaves when it dies after the mark and part of the subtree.
	seedIdentity(t, b, "identity-test-1", cutoff.Add(-time.Hour), map[string]any{"cleanup_pending": true})
	seedRow(t, b, "identity-test-1", "row-test-left", "pending", nil)
	got, err := s.Remove(t.Context(), guard(t), identityOf("identity-test-1"), cut)
	if err != nil || got != messagingmaint.Removed {
		t.Fatalf("resume: %s, %v", got, err)
	}
	if left := documents(t, b); len(left) != 0 {
		t.Fatalf("documents left = %v", left)
	}
}

func TestPurgeStopsWhenTheIdentityWasRecreated(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedIdentity(t, b, "identity-test-1", cutoff.Add(-time.Hour), nil)
	seedRow(t, b, "identity-test-1", "row-test-old", "done", map[string]any{"done_at": now})
	// After this purge sets the mark (call 1), another deleter finishes the purge and the
	// sender writes again: a fresh identity with a pending message, and no mark.
	calls := 0
	s.Docs = treeProbe{Store: b.Store, before: func() error {
		calls++
		if calls != 2 {
			return nil
		}
		if got, err := (messagingstore.Store{Docs: b.Store}).Remove(t.Context(), guard(t), identityOf("identity-test-1"), cut); err != nil || got != messagingmaint.Removed {
			t.Fatalf("overlapping purge: %s, %v", got, err)
		}
		seedIdentity(t, b, "identity-test-1", now, nil)
		seedRow(t, b, "identity-test-1", "row-test-new", "pending", nil)
		return nil
	}}
	got, err := s.Remove(t.Context(), guard(t), identityOf("identity-test-1"), cut)
	if err != nil || got != messagingmaint.Gone {
		t.Fatalf("purge: %s, %v; want gone and nothing deleted", got, err)
	}
	want := []string{"channel_identities/identity-test-1", "channel_identities/identity-test-1/inbox/row-test-new"}
	if left := documents(t, b); !slices.Equal(left, want) {
		t.Fatalf("documents left = %v: the sender's new identity and message must survive", left)
	}
}

func TestAnInboxRowIsDeletedAloneAndOnlyUnderAnIdentity(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedIdentity(t, b, "identity-test-1", now, map[string]any{"active": true, "uid": "uid-test-a"})
	seedRow(t, b, "identity-test-1", "row-test-done", "done", map[string]any{"done_at": cutoff})
	seedRow(t, b, "identity-test-1", "row-test-other", "done", map[string]any{"done_at": now})
	seed(t, b, "users/uid-test-a/inbox/row-test-foreign", map[string]any{"status": "done", "done_at": cutoff})
	rowOf := func(path string) messagingmaint.Candidate {
		return messagingmaint.Candidate{Pass: messagingmaint.PassInbox, Path: path, At: cutoff, Status: "done"}
	}
	if got, err := s.Remove(t.Context(), guard(t), rowOf("channel_identities/identity-test-1/inbox/row-test-done"), cut); err != nil || got != messagingmaint.Removed {
		t.Fatalf("owned row: %s, %v", got, err)
	}
	if got, err := s.Remove(t.Context(), guard(t), rowOf("users/uid-test-a/inbox/row-test-foreign"), cut); err != nil || got != messagingmaint.KeptForeign {
		t.Fatalf("foreign row: %s, %v", got, err)
	}
	want := []string{
		"channel_identities/identity-test-1", "channel_identities/identity-test-1/inbox/row-test-other", "users/uid-test-a/inbox/row-test-foreign",
	}
	if left := documents(t, b); !slices.Equal(left, want) {
		t.Fatalf("documents left = %v", left)
	}
}

func TestAnEndedGuardReadsAndDeletesNothing(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	seedProof(t, b, "proof-test-a", "uid-test-a", now)
	var ended queue.Guarded
	if _, err := s.Candidates(t.Context(), ended, messagingmaint.Query{Pass: messagingmaint.PassProofs, Cut: cut, Limit: 10}); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("candidates: %v, want ErrLease", err)
	}
	c := messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/proof-test-a", At: now, Owner: "uid-test-a"}
	if _, err := s.Remove(t.Context(), ended, c, cut); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("remove: %v, want ErrLease", err)
	}
	if !b.Exists(t, "channel_link_proofs/proof-test-a") {
		t.Fatal("a caller without a live guard deleted a row")
	}
}

func TestAScanTheStoreRefusesIsClassifiedAsRejected(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	for name, q := range map[string]messagingmaint.Query{
		"a page larger than the store allows": {Pass: messagingmaint.PassProofs, Cut: cut, Limit: 501},
		"a pass the store does not know":      {Pass: "albums", Cut: cut, Limit: 10},
	} {
		_, err := s.Candidates(t.Context(), guard(t), q)
		if err == nil {
			t.Fatalf("%s: accepted", name)
		}
		if got := outcomeOf(t, err); got != queue.Fail(messagingstore.CauseRejected) {
			t.Fatalf("%s: outcome %#v", name, got)
		}
	}
	if !slices.Equal(messagingstore.Causes(), []queue.Cause{messagingstore.CauseUnavailable, messagingstore.CauseRejected}) {
		t.Fatalf("Causes() = %v", messagingstore.Causes())
	}
}

func TestStaleDeletesRespectCurrentOwnerExpiryAndInboxState(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	const owner = "uid-test-a"
	const wait = "users/uid-test-a/channel_waitlist/imessage"
	const inbox = "channel_identities/id/inbox/row"
	seedProof(t, b, "proof", owner, now)
	seed(t, b, wait, map[string]any{"expires_at": now})
	seedRow(t, b, "id", "row", "done", map[string]any{"done_at": cutoff})
	proof := page(t, s, messagingmaint.PassProofs, messagingmaint.Cursor{}, 1)[0]
	entry := page(t, s, messagingmaint.PassWaitlist, messagingmaint.Cursor{}, 1)[0]
	entry.Owner = owner
	row := page(t, s, messagingmaint.PassInbox, messagingmaint.Cursor{}, 1)[0]
	check := func(c messagingmaint.Candidate, want messagingmaint.Disposition) {
		t.Helper()
		if got, err := s.Remove(t.Context(), guard(t), c, cut); err != nil || got != want {
			t.Fatalf("%s: %s, %v, want %s", c.Path, got, err, want)
		}
	}
	wrong := entry
	wrong.Owner = "uid-test-b"
	check(wrong, messagingmaint.KeptForeign)
	wrong = proof
	wrong.Path = wait
	check(wrong, messagingmaint.KeptForeign)
	seedProof(t, b, "proof", "uid-test-b", now)
	seed(t, b, wait, map[string]any{"expires_at": now.Add(time.Hour)})
	seedRow(t, b, "id", "row", "pending", nil)
	check(proof, messagingmaint.KeptForeign)
	check(entry, messagingmaint.KeptRecent)
	check(row, messagingmaint.KeptRecent)
	for _, path := range []string{proof.Path, "users/uid-test-a/channel_link_proofs/proof", "users/uid-test-b/channel_link_proofs/proof", wait, inbox} {
		if !b.Exists(t, path) {
			t.Errorf("stale delete removed %s", path)
		}
	}
	seedProof(t, b, "proof", owner, now)
	seed(t, b, wait, map[string]any{"expires_at": now})
	seedRow(t, b, "id", "row", "done", map[string]any{"done_at": cutoff})
	for _, c := range []messagingmaint.Candidate{proof, entry, row} {
		check(c, messagingmaint.Removed)
		check(c, messagingmaint.Gone)
	}
}

func TestGroupCursorSurvivesDeletedAnchorAndTiedTimes(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := messagingstore.Store{Docs: b.Store}
	for _, id := range []string{"b", "a"} {
		seedRow(t, b, id, "row", "done", map[string]any{"done_at": cutoff})
		seed(t, b, "users/"+id+"/channel_waitlist/same", map[string]any{"expires_at": now})
	}
	for _, pass := range []messagingmaint.Pass{messagingmaint.PassInbox, messagingmaint.PassWaitlist} {
		first := page(t, s, pass, messagingmaint.Cursor{}, 1)[0]
		_, first.Owner = messagingmaint.Decide(first, cut)
		if got, err := s.Remove(t.Context(), guard(t), first, cut); err != nil || got != messagingmaint.Removed {
			t.Fatalf("remove anchor: %s, %v", got, err)
		}
		next := page(t, s, pass, messagingmaint.Cursor{At: first.At, Path: first.Path}, 1)
		if len(next) != 1 || next[0].Path <= first.Path || !next[0].At.Equal(first.At) {
			t.Fatalf("%s after %s: %v", pass, first.Path, next)
		}
	}
}
