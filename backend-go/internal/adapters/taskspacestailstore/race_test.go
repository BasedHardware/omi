package taskspacestailstore

import (
	"errors"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestGrantRace(t *testing.T) {
	t.Parallel()
	f := open(t)
	token := f.state(t, "asana")
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	type response struct {
		grant api.Grant
		err   error
	}
	replies := make(chan response, 2)
	for range 2 {
		go func() {
			grant, err := f.store.Consume(ctx, call, "asana", token)
			replies <- response{grant, err}
		}()
	}
	var winner api.Grant
	for range 2 {
		reply := <-replies
		if errors.Is(reply.err, api.InvalidStateError{}) {
			continue
		}
		if reply.err != nil || winner != nil {
			t.Fatal("expected a single successful redemption", reply.err)
		}
		winner = reply.grant
	}
	if winner == nil || winner.Owner() != f.uid {
		t.Fatal("wrong owner")
	}
	f.seed(t, "account_deletions/"+f.uid, api.Document{"wipe_status": "pending_deletion"})
	if err := winner.Persist(ctx, call, api.Integration{Connected: true}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal("late marker missed", err)
	}
}

func TestConcurrentWrappedClaims(t *testing.T) {
	t.Parallel()
	f := open(t)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid}})
	type result struct {
		state string
		err   error
	}
	results := make(chan result, 2)
	for range 2 {
		go func() {
			state, err := f.store.Start(ctx, call, true)
			results <- result{state, err}
		}()
	}
	counts := map[string]int{}
	for range 2 {
		r := <-results
		if r.err != nil {
			t.Fatal(r.err)
		}
		counts[r.state]++
	}
	if counts[""] != 1 || counts["processing"] != 1 {
		t.Fatal(counts)
	}
}
